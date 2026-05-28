from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from flask_login import login_user, logout_user, login_required, current_user
from models import db, User, Setting

auth_bp = Blueprint('auth', __name__, url_prefix='/auth')


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('tenders.index'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')

        if not username or not password:
            flash('请输入用户名和密码', 'danger')
            return render_template('login.html')

        user = User.query.filter_by(username=username).first()

        if not user or not user.check_password(password):
            flash('用户名或密码错误', 'danger')
            return render_template('login.html')

        if not user.is_active:
            contact_phone = Setting.get('contact_phone')
            phone_hint = f' 如需咨询请联系：{contact_phone}' if contact_phone else ''
            if user.role == 'bidder' and user.reg_status == 'pending':
                flash(f'账户未审核，请等待审核通过后登录。{phone_hint}', 'danger')
            elif user.role == 'bidder' and user.reg_status == 'rejected':
                flash(f'注册申请已被拒绝。{phone_hint}', 'danger')
            else:
                flash('账户已被禁用，无法登录', 'danger')
            return render_template('login.html')

        login_user(user)
        session['csrf_token'] = __import__('secrets').token_hex(16)

        if user.must_change_password:
            flash('首次登录，请修改密码', 'warning')
            return redirect(url_for('auth.change_password'))

        flash(f'欢迎回来，{user.display_name}', 'success')
        return redirect(url_for('tenders.index'))

    return render_template('login.html')


@auth_bp.route('/logout')
@login_required
def logout():
    logout_user()
    session.clear()
    return redirect(url_for('auth.login'))


@auth_bp.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('tenders.index'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        company_name = request.form.get('company_name', '').strip()
        credit_code = request.form.get('credit_code', '').strip()
        contact_person = request.form.get('contact_person', '').strip()
        phone = request.form.get('phone', '').strip()
        email = request.form.get('email', '').strip()
        password = request.form.get('password', '')
        confirm_password = request.form.get('confirm_password', '')

        missing = []
        if not username:
            missing.append('用户名')
        if not company_name:
            missing.append('公司名称')
        if not credit_code:
            missing.append('统一社会信用代码')
        if not contact_person:
            missing.append('联系人')
        if not phone:
            missing.append('联系电话')
        if not email:
            missing.append('邮箱')
        if not password:
            missing.append('登录密码')

        if missing:
            flash(f'请填写：{", ".join(missing)}', 'danger')
            return render_template('register.html')

        if password != confirm_password:
            flash('两次密码输入不一致', 'danger')
            return render_template('register.html')

        if len(password) < 6:
            flash('密码长度不能少于6位', 'danger')
            return render_template('register.html')

        existing_username = User.query.filter_by(username=username).first()
        if existing_username:
            flash('该用户名已被使用', 'danger')
            return render_template('register.html')

        user = User(
            username=username,
            bidder_code=credit_code,
            bidder_company_name=company_name,
            contact_person=contact_person,
            phone=phone,
            email=email,
            role='bidder',
            reg_status='pending'
        )
        user.set_password(password)
        db.session.add(user)
        db.session.commit()

        flash('注册成功，请等待招采主管审核', 'success')
        return redirect(url_for('auth.login'))

    return render_template('register.html')


@auth_bp.route('/change_password', methods=['GET', 'POST'])
@login_required
def change_password():
    if request.method == 'POST':
        action = request.form.get('action', '')

        # Save supervisor/buyer name
        if action == 'profile':
            if request.form.get('csrf_token') != session.get('csrf_token'):
                flash('CSRF令牌验证失败，请重试', 'danger')
                return render_template('change_password.html')

            name = request.form.get('name', '').strip()
            phone = request.form.get('phone', '').strip()
            current_user.name = name or None
            current_user.phone = phone or None
            db.session.commit()
            flash('个人信息已更新', 'success')
            return redirect(url_for('auth.change_password'))

        # Save bidder profile info
        if action == 'bidder_profile':
            if request.form.get('csrf_token') != session.get('csrf_token'):
                flash('CSRF令牌验证失败，请重试', 'danger')
                return render_template('change_password.html')

            current_user.contact_person = request.form.get('contact_person', '').strip() or None
            current_user.phone = request.form.get('phone', '').strip() or None
            current_user.email = request.form.get('email', '').strip() or None
            db.session.commit()
            flash('个人信息已更新', 'success')
            return redirect(url_for('auth.change_password'))

        # Change password
        old_password = request.form.get('old_password', '')
        new_password = request.form.get('new_password', '')
        confirm_password = request.form.get('confirm_password', '')

        if request.form.get('csrf_token') != session.get('csrf_token'):
            flash('CSRF令牌验证失败，请重试', 'danger')
            return render_template('change_password.html')

        if not current_user.check_password(old_password):
            flash('旧密码错误', 'danger')
            return render_template('change_password.html')

        if new_password != confirm_password:
            flash('两次新密码输入不一致', 'danger')
            return render_template('change_password.html')

        if len(new_password) < 6:
            flash('新密码长度不能少于6位', 'danger')
            return render_template('change_password.html')

        current_user.set_password(new_password)
        current_user.must_change_password = False
        db.session.commit()
        session['csrf_token'] = __import__('secrets').token_hex(16)

        flash('密码修改成功', 'success')
        return redirect(url_for('tenders.index'))

    return render_template('change_password.html')
