from flask import render_template, request, send_from_directory
from flask_login import login_required
from flask_restx import abort

from . import server, constants

app = server.app


# send_from_directory rejects paths that escape book_path (e.g. dirname "..") with 404.
@app.route('/icon/<dirname>')
@login_required
def icon(dirname):
    return send_from_directory(constants.book_path, f"{dirname}/icon.ico", mimetype='image/x-icon')


@app.route('/image/<dirname>/<filename>')
@login_required
def image(dirname, filename):
    return send_from_directory(constants.book_path, f"{dirname}/{filename}")


@app.route('/sw.js')
def service_worker():
    from flask import send_from_directory
    response = send_from_directory(app.static_folder, 'sw.js')
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    return response


@app.route('/')
def index_page():
    return render_template('index.html')


@app.route('/books/<uid>')
@login_required
def book_page(uid):
    return render_template('book.html')


@app.route('/login')
def login_page():
    return render_template('login.html')


@app.route('/signup')
def signup_page():
    if request.headers.get('X-Forwarded-For') is not None:
        abort(403, "Signup is disabled behind proxy")
    return render_template('signup.html')


def init():
    pass
