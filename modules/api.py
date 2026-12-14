from flask import Blueprint, request
from flask_login import login_user, logout_user
from flask_restx import Api, Resource, fields, reqparse
from werkzeug.datastructures import FileStorage

from . import auth, downloads, library
from .auth import is_admin_request, login_required_api
from .extensions import db
from .models import Book, Download

bp = Blueprint("api", __name__, url_prefix="/api")
api = Api(bp, title="Book Manager API", description="API for Book Manager", doc="/docs")


def form_parser(*fields_spec, admin=False):
    """RequestParser over form fields; each spec is (name, required, help) or (name, required, help, type, location)."""
    parser = reqparse.RequestParser()
    for name, required, help_text, *rest in fields_spec:
        arg_type, location = rest if rest else (str, "form")
        parser.add_argument(name, type=arg_type, required=required, help=help_text, location=location)
    if admin:
        parser.add_argument("admin_key", type=str, required=False, help="Admin key for authentication",
                            location="form")
    return parser


message_output = api.model("Message", {"message": fields.String(description="Response message")})

book_post_input = form_parser(
    ("title", False, "Title of the book"),
    ("uid", True, "Unique identifier of the book"),
    ("source", False, "Source of the book"),
    ("file", True, "File content of the book", FileStorage, "files"),
    admin=True)
book_prepare_input = form_parser(
    ("link", True, "Api link to download"),
    ("auth", True, "Auth info to download"),
    ("title", False, "Title of the book"),
    ("uid", True, "Unique identifier of the book"),
    ("source", False, "Source of the book"),
    admin=True)
book_put_input = form_parser(
    ("title", True, "Title of the book"),
    ("uid", True, "Unique identifier of the book"),
    ("source", False, "Source of the book"),
    ("dirname", True, "dirname of the book"),
    admin=True)
book_uid_input = form_parser(("uid", True, "Unique identifier of the book"), admin=True)
book_get_input = form_parser(("uid", True, "Unique identifier of the book", str, "args"))
index_get_input = reqparse.RequestParser()
index_get_input.add_argument("begin", type=int, default=1, help="Begin book order", location="args")
index_get_input.add_argument("count", type=int, default=10, help="Number of items", location="args")
credentials_input = form_parser(("username", True, "Username"), ("password", True, "Password"))

book_get_output = api.model("BookStatus", {
    "title": fields.String(description="Book title"),
    "source": fields.String(description="Book source"),
    "dirname": fields.String(description="Book dirname"),
    "files": fields.List(fields.String, description="List of image files"),
})
index_get_output = api.model("BookIndex", {
    "books": fields.List(fields.Nested(api.model("BookItem", {
        "title": fields.String(description="Book title"),
        "uid": fields.String(description="Unique identifier of the book"),
        "dirname": fields.String(description="Directory name of the book"),
        "source": fields.String(description="Source of the book"),
    })), description="List of books"),
    "length": fields.Integer(description="Number of books returned"),
    "total": fields.Integer(description="Total number of books"),
    "downloads": fields.Integer(description="Number of remaining downloads"),
    "download_infos": fields.Integer(description="Number of remaining download infos"),
})
download_status_output = api.model("DownloadStatus", {
    "downloads": fields.Integer(description="Number of remaining downloads"),
    "download_infos": fields.Integer(description="Number of remaining download infos"),
})

ADMIN_REQUIRED = ({"message": "admin required"}, 403)


def download_counts() -> dict:
    return {
        "downloads": Book.query.filter_by(completed=False).count(),
        "download_infos": Download.query.count(),
    }


@api.route("/book/prepare")
class BookPrepare(Resource):
    @api.doc("prepare_book")
    @api.expect(book_prepare_input)
    @api.marshal_with(message_output)
    def post(self):
        args = book_prepare_input.parse_args()
        if not is_admin_request(args["admin_key"]):
            return ADMIN_REQUIRED
        downloads.prepare_download(title=args["title"], uid=args["uid"], dirname=downloads.new_dirname(args["uid"]),
                                   source=args["source"], auth=args["auth"], link=args["link"])
        db.session.commit()
        return {"message": "Book download prepared"}, 200


@api.route("/book")
class BookResource(Resource):
    @api.doc("create_book")
    @api.expect(book_post_input)
    @api.marshal_with(message_output)
    def post(self):
        args = book_post_input.parse_args()
        if not is_admin_request(args["admin_key"]):
            return ADMIN_REQUIRED
        try:
            ok = downloads.start_download(file_content=args["file"].read(), title=args["title"], uid=args["uid"],
                                          dirname=downloads.new_dirname(args["uid"]), source=args["source"])
        except ValueError as e:
            return {"message": f"Invalid torrent file: {e}"}, 400
        if not ok:
            return {"message": "qBittorrent refused the torrent"}, 502
        db.session.commit()
        return {"message": "Book download started"}, 200

    @api.doc("migrate_book")
    @api.expect(book_put_input)
    @api.marshal_with(message_output)
    def put(self):
        args = book_put_input.parse_args()
        if not is_admin_request(args["admin_key"]):
            return ADMIN_REQUIRED
        dirname = args["dirname"]
        path = library.root() / dirname
        if "/" in dirname or "\\" in dirname or dirname in ("", ".", "..") or not path.is_dir():
            return {"message": "Directory not found"}, 404
        if Book.query.filter_by(uid=args["uid"]).first():
            return {"message": "Book with this UID already exists"}, 409
        db.session.add(Book(uid=args["uid"], title=args["title"], dirname=dirname, completed=True,
                            source=args["source"], torrent_hash="UNKNOWN"))
        db.session.commit()
        return {"message": "Book migrated successfully"}, 200

    @api.doc("get_book_status")
    @api.expect(book_get_input)
    @api.marshal_with(book_get_output)
    @login_required_api
    def get(self):
        args = book_get_input.parse_args()
        book = Book.query.filter_by(uid=args["uid"], completed=True).first()
        if not book:
            return {"message": "Book not found"}, 404
        return {
            "title": book.title,
            "source": book.source,
            "dirname": book.dirname,
            "files": library.images(library.book_dir(book)),
        }, 200

    @api.doc("remove_book")
    @api.expect(book_uid_input)
    @api.marshal_with(message_output)
    def delete(self):
        args = book_uid_input.parse_args()
        if not is_admin_request(args["admin_key"]):
            return ADMIN_REQUIRED
        book = Book.query.filter_by(uid=args["uid"], completed=True).first()
        if not book:
            return {"message": "Book not found"}, 404
        library.remove_files(book)
        db.session.delete(book)
        db.session.commit()
        return {"message": "Book removed successfully"}, 200


@api.route("/book/pull")
class BookPull(Resource):
    @api.doc("pull_book")
    @api.expect(book_uid_input)
    @api.marshal_with(message_output)
    def post(self):
        """Move a book to the top of the index by re-inserting it with a new id."""
        args = book_uid_input.parse_args()
        if not is_admin_request(args["admin_key"]):
            return ADMIN_REQUIRED
        book = Book.query.filter_by(uid=args["uid"], completed=True).first()
        if not book:
            return {"message": "Book not found"}, 404
        copy = Book(uid=book.uid, title=book.title, dirname=book.dirname, completed=True, source=book.source,
                    torrent_hash=book.torrent_hash)
        db.session.delete(book)
        db.session.flush()
        db.session.add(copy)
        db.session.commit()
        return {"message": "Book pulled successfully"}, 200


@api.route("/index")
class Index(Resource):
    @api.doc("get_index")
    @api.expect(index_get_input)
    @api.marshal_with(index_get_output)
    @login_required_api
    def get(self):
        args = index_get_input.parse_args()
        begin, count = args["begin"], args["count"]
        if begin < 1 or count < 1 or count > 100:
            return {"message": "Invalid parameters"}, 400
        completed = Book.query.filter_by(completed=True)
        books = completed.order_by(Book.id.desc()).offset(begin - 1).limit(count).all()
        return {
            "books": [{"title": b.title, "uid": b.uid, "dirname": b.dirname, "source": b.source} for b in books],
            "length": len(books),
            "total": completed.count(),
            **download_counts(),
        }, 200


@api.route("/downloads/status")
class DownloadStatus(Resource):
    @api.doc("get_download_status")
    @api.marshal_with(download_status_output)
    @login_required_api
    def get(self):
        return download_counts(), 200


@api.route("/login")
class Login(Resource):
    @api.doc("login")
    @api.expect(credentials_input)
    @api.marshal_with(message_output)
    def post(self):
        args = credentials_input.parse_args()
        user = auth.try_login(args["username"], args["password"])
        if not user:
            return {"message": "Invalid username or password"}, 403
        login_user(user, remember=True)
        return {"message": "Login successful"}, 200


@api.route("/signup")
class Signup(Resource):
    @api.doc("signup")
    @api.expect(credentials_input)
    @api.marshal_with(message_output)
    def post(self):
        if request.headers.get("X-Forwarded-For") is not None:
            return {"message": "Signup is disabled behind proxy"}, 403
        args = credentials_input.parse_args()
        user = auth.create_user(args["username"], args["password"])
        if not user:
            return {"message": "Signup Failed"}, 401
        login_user(user)
        return {"message": "Signup successful"}, 200


@api.route("/logout")
class Logout(Resource):
    @api.doc("logout")
    @api.marshal_with(message_output)
    @login_required_api
    def post(self):
        logout_user()
        return {"message": "Logout successful"}, 200
