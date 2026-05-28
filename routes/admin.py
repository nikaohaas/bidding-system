from flask import Blueprint, render_template, request, redirect, url_for, flash, session, abort
from flask_login import login_required, current_user
from models import db, User, Bid, Tender, Project, Setting, utc8now
from routes import supervisor_required, supervisor_or_buyer_required

admin_bp = Blueprint('admin', __name__)


# ------- 招采员管理 (主管专用) -------

@admin_bp.route('/admin/users')
@login_required
@supervisor_required
def admin_users():
    buyers = User.query.filter_by(role='buyer').order_by(User.created_at.desc()).all()
    return render_template('admin_users.html', buyers=buyers)


@admin_bp.route('/admin/users/create', methods=['POST'])
@login_required
@supervisor_required
def admin_users_create():
    if request.form.get('csrf_token') != session.get('csrf_token'):
        flash('CSRF令牌验证失败', 'danger')
        return redirect(url_for('admin.admin_users'))

    username = request.form.get('username', '').strip()
    password = request.form.get('password', '')
    name = request.form.get('name', '').strip()
    phone = request.form.get('phone', '').strip()

    if not username or not password:
        flash('请填写用户名和密码', 'danger')
        return redirect(url_for('admin.admin_users'))

    if len(password) < 6:
        flash('密码长度不能少于6位', 'danger')
        return redirect(url_for('admin.admin_users'))

    if User.query.filter_by(username=username).first():
        flash('用户名已存在', 'danger')
        return redirect(url_for('admin.admin_users'))

    user = User(username=username, role='buyer', name=name or None, phone=phone or None)
    user.set_password(password)
    db.session.add(user)
    db.session.commit()
    flash(f'招采员 "{name or username}" 创建成功', 'success')
    return redirect(url_for('admin.admin_users'))


@admin_bp.route('/admin/users/<int:user_id>/toggle', methods=['POST'])
@login_required
@supervisor_required
def admin_users_toggle(user_id):
    if request.form.get('csrf_token') != session.get('csrf_token'):
        abort(403)

    user = db.session.get(User, user_id)
    if not user or user.role != 'buyer':
        abort(404)

    user.is_disabled = not user.is_disabled
    db.session.commit()
    status = '禁用' if user.is_disabled else '启用'
    flash(f'招采员 "{user.username}" 已{status}', 'success')
    return redirect(url_for('admin.admin_users'))


# ------- 投标单位管理 (主管专用) -------

@admin_bp.route('/admin/bidders')
@login_required
@supervisor_required
def admin_bidders():
    status_filter = request.args.get('status', 'all')
    query = User.query.filter_by(role='bidder')
    if status_filter == 'disabled':
        query = query.filter_by(is_disabled=True)
    elif status_filter == 'active':
        query = query.filter_by(is_disabled=False, reg_status='approved')
    else:
        query = query.filter(User.reg_status.in_(['approved', 'rejected']))
    bidders = query.order_by(User.created_at.desc()).all()
    return render_template('admin_bidders.html', bidders=bidders, status_filter=status_filter)


@admin_bp.route('/admin/bidders/<int:user_id>/disable', methods=['POST'])
@login_required
@supervisor_required
def admin_bidders_disable(user_id):
    if request.form.get('csrf_token') != session.get('csrf_token'):
        abort(403)

    bidder = db.session.get(User, user_id)
    if not bidder or bidder.role != 'bidder':
        abort(404)

    reason = request.form.get('disabled_reason', '').strip()
    bidder.is_disabled = True
    bidder.disabled_reason = reason

    # Find all effective bids by this bidder on unopened tenders and invalidate them
    affected_bids = Bid.query.join(Tender).filter(
        Bid.bidder_id == bidder.id,
        Bid.is_withdrawn == False,
        Bid.is_invalid_by_admin == False,
        Tender.is_opened == False
    ).all()

    for bid in affected_bids:
        bid.is_invalid_by_admin = True
        tender = db.session.get(Tender, bid.tender_id)
        if tender and tender.bid_count > 0:
            tender.bid_count -= 1

    db.session.commit()
    flash(f'投标单位 "{bidder.bidder_company_name}" 已被禁用', 'success')
    return redirect(url_for('admin.admin_bidders'))


@admin_bp.route('/admin/bidders/<int:user_id>/enable', methods=['POST'])
@login_required
@supervisor_required
def admin_bidders_enable(user_id):
    if request.form.get('csrf_token') != session.get('csrf_token'):
        abort(403)

    bidder = db.session.get(User, user_id)
    if not bidder or bidder.role != 'bidder':
        abort(404)

    bidder.is_disabled = False
    bidder.disabled_reason = None
    # Do NOT restore bids — per spec
    db.session.commit()
    flash(f'投标单位 "{bidder.bidder_company_name}" 已启用', 'success')
    return redirect(url_for('admin.admin_bidders'))


# ------- 注册审核 (主管和招采员) -------

@admin_bp.route('/admin/bidders/pending')
@login_required
@supervisor_or_buyer_required
def admin_bidders_pending():
    pending = User.query.filter_by(role='bidder', reg_status='pending').order_by(User.created_at.desc()).all()
    return render_template('admin_bidders_pending.html', pending_list=pending)


@admin_bp.route('/admin/bidders/<int:user_id>/approve', methods=['POST'])
@login_required
@supervisor_or_buyer_required
def admin_bidders_approve(user_id):
    if request.form.get('csrf_token') != session.get('csrf_token'):
        abort(403)

    bidder = db.session.get(User, user_id)
    if not bidder or bidder.role != 'bidder' or bidder.reg_status != 'pending':
        abort(404)

    bidder.reg_status = 'approved'
    # bidder_code is the unified social credit code from registration, keep it as-is
    db.session.commit()
    flash(f'投标单位 "{bidder.bidder_company_name}" 审核通过', 'success')
    return redirect(url_for('admin.admin_bidders_pending'))


@admin_bp.route('/admin/bidders/<int:user_id>/reject', methods=['POST'])
@login_required
@supervisor_or_buyer_required
def admin_bidders_reject(user_id):
    if request.form.get('csrf_token') != session.get('csrf_token'):
        abort(403)

    bidder = db.session.get(User, user_id)
    if not bidder or bidder.role != 'bidder' or bidder.reg_status != 'pending':
        abort(404)

    bidder.reg_status = 'rejected'
    db.session.commit()
    flash(f'已拒绝投标单位 "{bidder.bidder_company_name}" 的注册申请', 'success')
    return redirect(url_for('admin.admin_bidders_pending'))


# ------- 系统设置 (主管专用) -------

@admin_bp.route('/admin/settings', methods=['GET', 'POST'])
@login_required
@supervisor_required
def admin_settings():
    if request.method == 'POST':
        contact_phone = request.form.get('contact_phone', '').strip()
        setting = Setting.query.filter_by(key='contact_phone').first()
        if setting:
            setting.value = contact_phone
        else:
            db.session.add(Setting(key='contact_phone', value=contact_phone))
        db.session.commit()
        flash('联系号码已保存', 'success')
        return redirect(url_for('admin.admin_settings'))

    contact_phone = Setting.get('contact_phone')
    return render_template('admin_settings.html', contact_phone=contact_phone)


# ------- 项目管理 (主管和招采员) -------

@admin_bp.route('/admin/projects')
@login_required
@supervisor_or_buyer_required
def admin_projects():
    projects = Project.query.order_by(Project.created_at.desc()).all()
    return render_template('admin_projects.html', projects=projects)


@admin_bp.route('/admin/projects/create', methods=['POST'])
@login_required
@supervisor_or_buyer_required
def admin_projects_create():
    if request.form.get('csrf_token') != session.get('csrf_token'):
        abort(403)

    name = request.form.get('name', '').strip()
    description = request.form.get('description', '').strip()

    if not name:
        flash('请输入项目名称', 'danger')
        return redirect(url_for('admin.admin_projects'))

    project = Project(name=name, description=description, created_by=current_user.id)
    db.session.add(project)
    db.session.commit()
    flash(f'项目 "{name}" 创建成功', 'success')
    return redirect(url_for('admin.admin_projects'))


@admin_bp.route('/admin/projects/<int:project_id>/edit', methods=['POST'])
@login_required
@supervisor_or_buyer_required
def admin_projects_edit(project_id):
    if request.form.get('csrf_token') != session.get('csrf_token'):
        abort(403)

    project = db.session.get(Project, project_id)
    if not project:
        abort(404)

    name = request.form.get('name', '').strip()
    description = request.form.get('description', '').strip()

    if not name:
        flash('请输入项目名称', 'danger')
        return redirect(url_for('admin.admin_projects'))

    project.name = name
    project.description = description
    db.session.commit()
    flash(f'项目 "{name}" 已更新', 'success')
    return redirect(url_for('admin.admin_projects'))


@admin_bp.route('/admin/projects/<int:project_id>/toggle', methods=['POST'])
@login_required
@supervisor_or_buyer_required
def admin_projects_toggle(project_id):
    if request.form.get('csrf_token') != session.get('csrf_token'):
        abort(403)

    project = db.session.get(Project, project_id)
    if not project:
        abort(404)

    project.is_active = not project.is_active
    db.session.commit()
    status = '启用' if project.is_active else '停用'
    flash(f'项目 "{project.name}" 已{status}', 'success')
    return redirect(url_for('admin.admin_projects'))

