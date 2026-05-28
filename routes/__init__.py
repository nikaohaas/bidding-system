from functools import wraps
from flask import abort
from flask_login import current_user


def supervisor_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated or current_user.role != 'supervisor':
            abort(403)
        return f(*args, **kwargs)
    return decorated_function


def supervisor_or_buyer_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated or current_user.role not in ('supervisor', 'buyer'):
            abort(403)
        return f(*args, **kwargs)
    return decorated_function


def bidder_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated or current_user.role != 'bidder':
            abort(403)
        if current_user.is_disabled or current_user.reg_status != 'approved':
            abort(403)
        return f(*args, **kwargs)
    return decorated_function
