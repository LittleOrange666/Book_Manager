from flask import Blueprint, abort, current_app, redirect, render_template, send_from_directory
from flask_login import login_required

bp = Blueprint("pages", __name__)


# @login_required must stay below @bp.route. send_from_directory answers 404 for paths that escape
# BOOK_PATH (e.g. dirname "..").
@bp.route('/icon/<dirname>')
@login_required
def icon(dirname):
    return send_from_directory(current_app.config["BOOK_PATH"], f"{dirname}/icon.ico", mimetype='image/x-icon')


@bp.route('/image/<dirname>/<filename>')
@login_required
def image(dirname, filename):
    return send_from_directory(current_app.config["BOOK_PATH"], f"{dirname}/{filename}")


@bp.route('/sw.js')
def service_worker():
    response = send_from_directory(current_app.static_folder, 'sw.js')
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    return response


@bp.route('/api-docs')
def api_docs():
    return redirect('/api/docs', code=301)


@bp.route('/')
def index_page():
    return render_template('index.html')


@bp.route('/books/<uid>')
@login_required
def book_page(uid):
    return render_template('book.html')


@bp.route('/login')
def login_page():
    return render_template('login.html', allow_signup=current_app.config["ALLOW_SIGNUP"])


@bp.route('/signup')
def signup_page():
    if not current_app.config["ALLOW_SIGNUP"]:
        abort(403, "Signup is disabled")
    return render_template('signup.html')
