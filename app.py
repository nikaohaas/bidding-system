import json
import os
import sys
import secrets
import webbrowser
import threading
from flask import Flask, render_template, session, request, redirect, url_for
from models import db, User, utc8now
from flask_login import LoginManager, current_user

# ── Path helpers for PyInstaller ──────────────────────────────────────────────

def get_app_path():
    """Data directory: next to the executable (portable)."""
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

def get_resource_path():
    """Resource directory: inside the bundle (templates, static)."""
    if getattr(sys, 'frozen', False):
        return sys._MEIPASS
    return os.path.dirname(os.path.abspath(__file__))


# ── App Factory ───────────────────────────────────────────────────────────────

def create_app():
    app = Flask(
        __name__,
        template_folder=os.path.join(get_resource_path(), 'templates'),
        static_folder=os.path.join(get_resource_path(), 'static')
    )

    app.config['SECRET_KEY'] = secrets.token_hex(32)
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + os.path.join(get_app_path(), 'bidding.db').replace('\\', '/')
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    app.config['UPLOAD_FOLDER'] = os.path.join(get_app_path(), 'uploads')
    app.config['MAX_CONTENT_LENGTH'] = 20 * 1024 * 1024  # 20 MB

    # Create upload directories
    for subdir in ('tender_attachments', 'bid_attachments'):
        os.makedirs(os.path.join(app.config['UPLOAD_FOLDER'], subdir), exist_ok=True)

    # Init database
    db.init_app(app)

    # Flask-Login
    login_manager = LoginManager()
    login_manager.init_app(app)
    login_manager.login_view = 'auth.login'
    login_manager.login_message = '请先登录'
    login_manager.login_message_category = 'warning'

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, int(user_id))

    # ── CSRF & global context ──────────────────────────────────────────────

    @app.before_request
    def ensure_csrf_token():
        if 'csrf_token' not in session:
            session['csrf_token'] = secrets.token_hex(16)

    @app.context_processor
    def inject_globals():
        return {
            'now': utc8now(),
            'csrf_token': session.get('csrf_token', ''),
        }

    # ── Template filters ──────────────────────────────────────────────────

    @app.template_filter('from_json')
    def from_json_filter(value):
        try:
            return json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return {}

    # ── Error handlers ────────────────────────────────────────────────────

    @app.errorhandler(403)
    def forbidden(e):
        return render_template('error.html', message='无权访问该页面'), 403

    @app.errorhandler(404)
    def not_found(e):
        return render_template('error.html', message='页面不存在'), 404

    @app.errorhandler(413)
    def too_large(e):
        return render_template('error.html', message='文件过大，单个文件不能超过20MB'), 413

    # ── Register blueprints ───────────────────────────────────────────────

    from routes.auth import auth_bp
    from routes.admin import admin_bp
    from routes.tenders import tenders_bp
    from routes.bids import bids_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(tenders_bp)
    app.register_blueprint(bids_bp)

    # ── Create tables & seed admin ────────────────────────────────────────

    with app.app_context():
        db.create_all()
        if not User.query.filter_by(username='admin').first():
            admin = User(
                username='admin',
                role='supervisor',
                must_change_password=True
            )
            admin.set_password('admin123')
            db.session.add(admin)
            db.session.commit()

    return app


# ── Entry point ─────────────────────────────────────────────────────────────

if __name__ == '__main__':
    app = create_app()

    # Open browser after a short delay
    def open_browser():
        import time
        time.sleep(1.5)
        webbrowser.open('http://127.0.0.1:8000')

    threading.Thread(target=open_browser, daemon=True).start()

    print('=' * 60)
    print('  德盛城招标采购系统 v1.0')
    print('  ────────────────────────────────')
    print('  访问地址: http://127.0.0.1:8000')
    print('  管理员账号: admin / admin123')
    print('  (首次登录强制修改密码)')
    print('  ────────────────────────────────')
    print('  按 Ctrl+C 停止服务器')
    print('=' * 60)

    app.run(host='0.0.0.0', port=8000, debug=True, threaded=True)
