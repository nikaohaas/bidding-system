import json
import os
from flask import (Blueprint, render_template, request, redirect, url_for,
                   flash, session, abort, current_app, send_file)
from flask_login import login_required, current_user
from models import db, User, Tender, TenderAttachment, Bid, BidRevision, BidAttachment, TenderLog, TenderAllowedBidder, Project, allowed_file, unique_filename, utc8now
from routes import supervisor_required, supervisor_or_buyer_required

tenders_bp = Blueprint('tenders', __name__)


# ------- 首页：招标列表 -------

@tenders_bp.route('/')
def index():
    project_id = request.args.get('project_id', type=int)
    query = Tender.query
    if project_id:
        query = query.filter_by(project_id=project_id)
    tenders = query.all()
    now = utc8now()
    projects = Project.query.filter_by(is_active=True).order_by(Project.created_at.desc()).all()

    # For supervisor/buyer: show which companies have bid on each tender
    tender_bidders = {}
    if current_user.is_authenticated and current_user.role in ('supervisor', 'buyer'):
        effective_bids = Bid.query.filter(
            Bid.is_withdrawn == False,
            Bid.is_invalid_by_admin == False
        ).options(db.joinedload(Bid.bidder)).all()
        for bid in effective_bids:
            if bid.bidder and bid.bidder.bidder_company_name:
                tender_bidders.setdefault(bid.tender_id, []).append(bid.bidder.bidder_company_name)

    def sort_key(t):
        # Priority: bidding > qa > winner > unopened > lapsed
        if t.is_bidding_open:
            group = 0
        elif t.is_in_qa_period:
            group = 1
        elif t.winner_announced:
            group = 2
        elif t.is_lapsed():
            group = 4
        else:
            group = 3
        diff = abs((t.open_time - now).total_seconds())
        return (group, diff)

    tenders.sort(key=sort_key)
    return render_template('index.html', tenders=tenders, projects=projects,
                           tender_bidders=tender_bidders, current_project_id=project_id)


# ------- 招标详情 -------

@tenders_bp.route('/tenders/<int:tender_id>')
def tender_detail(tender_id):
    tender = db.session.get(Tender, tender_id)
    if not tender:
        abort(404)

    # Check access for non-public tenders
    if tender.allowed_bidders.count() > 0:
        if not current_user.is_authenticated:
            flash('请先登录', 'warning')
            return redirect(url_for('auth.login', next=request.path))
        if current_user.role == 'bidder' and not tender.is_bidder_allowed(current_user.id):
            flash('您没有权限查看该招标信息', 'danger')
            return redirect(url_for('tenders.index'))

    my_bid = None
    if current_user.is_authenticated and current_user.role == 'bidder':
        my_bid = Bid.query.filter_by(
            tender_id=tender.id,
            bidder_id=current_user.id,
            is_withdrawn=False,
            is_invalid_by_admin=False
        ).first()

    # Pre-load allowed bidders with their user info
    allowed_list = TenderAllowedBidder.query.options(
        db.joinedload(TenderAllowedBidder.bidder)
    ).filter_by(tender_id=tender.id).all() if current_user.is_authenticated and current_user.role in ('supervisor', 'buyer') else []

    return render_template('tender_detail.html', tender=tender, my_bid=my_bid, allowed_list=allowed_list)


# ------- 发布招标 -------

@tenders_bp.route('/tenders/create', methods=['GET', 'POST'])
@login_required
@supervisor_or_buyer_required
def tender_create():
    approved_bidders = User.query.filter_by(role='bidder', reg_status='approved', is_disabled=False)\
        .order_by(User.bidder_company_name).all()
    projects = Project.query.filter_by(is_active=True).order_by(Project.created_at.desc()).all()

    if request.method == 'POST':
        title = request.form.get('title', '').strip()
        content = request.form.get('content', '').strip()
        open_date = request.form.get('open_date', '').strip()
        open_time_str = request.form.get('open_time', '').strip()
        qa_date = request.form.get('qa_date', '').strip()
        qa_time_str = request.form.get('qa_time', '').strip()
        project_id = request.form.get('project_id', type=int)
        csrf = request.form.get('csrf_token')

        if csrf != session.get('csrf_token'):
            flash('CSRF令牌验证失败', 'danger')
            return render_template('tender_create.html', approved_bidders=approved_bidders, projects=projects)

        errors = []
        if not title:
            errors.append('请输入招标标题')
        if not content:
            errors.append('请输入招标正文')
        if not open_date:
            errors.append('请选择开标日期')
        if not open_time_str:
            errors.append('请选择开标时间')
        if not qa_date:
            errors.append('请选择答疑结束日期')
        if not qa_time_str:
            errors.append('请选择答疑结束时间')

        if errors:
            for e in errors:
                flash(e, 'danger')
            return render_template('tender_create.html', approved_bidders=approved_bidders, projects=projects)

        try:
            open_time = datetime_from_input(f"{open_date} {open_time_str}")
            if open_time <= utc8now():
                flash('开标时间必须在当前时间之后', 'danger')
                return render_template('tender_create.html', approved_bidders=approved_bidders, projects=projects)
        except (ValueError, TypeError):
            flash('开标时间格式不正确', 'danger')
            return render_template('tender_create.html', approved_bidders=approved_bidders, projects=projects)

        try:
            qa_end_time = datetime_from_input(f"{qa_date} {qa_time_str}")
        except (ValueError, TypeError):
            flash('答疑结束时间格式不正确', 'danger')
            return render_template('tender_create.html', approved_bidders=approved_bidders, projects=projects)

        if open_time < qa_end_time:
            flash('开标时间不得早于答疑结束时间', 'danger')
            return render_template('tender_create.html', approved_bidders=approved_bidders, projects=projects)

        is_public = request.form.get('public_bidding') == 'on'
        selected_bidders = request.form.getlist('allowed_bidders')
        if not is_public and not selected_bidders:
            flash('请至少选择一个可投标单位，或勾选公开招标', 'danger')
            return render_template('tender_create.html', approved_bidders=approved_bidders, projects=projects)

        tender = Tender(
            title=title,
            content=content,
            project_id=project_id or None,
            qa_end_time=qa_end_time,
            open_time=open_time,
            created_by=current_user.id
        )
        db.session.add(tender)
        db.session.flush()  # Get tender.id

        # Handle file attachments
        files = request.files.getlist('attachments')
        upload_dir = os.path.join(current_app.config['UPLOAD_FOLDER'], 'tender_attachments')
        os.makedirs(upload_dir, exist_ok=True)

        for f in files:
            if f and f.filename:
                if not allowed_file(f.filename):
                    flash(f'文件 "{f.filename}" 类型不被允许，已跳过', 'warning')
                    continue
                fname = unique_filename(f.filename)
                fpath = os.path.join(upload_dir, fname)
                f.save(fpath)
                attachment = TenderAttachment(
                    tender_id=tender.id,
                    file_path=os.path.join('tender_attachments', fname),
                    original_name=f.filename
                )
                db.session.add(attachment)

        # Save allowed bidders (if not public bidding)
        if not is_public:
            for bidder_id in selected_bidders:
                if bidder_id.isdigit():
                    db.session.add(TenderAllowedBidder(tender_id=tender.id, bidder_id=int(bidder_id)))

        db.session.commit()
        flash('招标信息发布成功', 'success')
        return redirect(url_for('tenders.tender_detail', tender_id=tender.id))

    return render_template('tender_create.html', approved_bidders=approved_bidders, projects=projects)


# ------- 修改招标 -------

@tenders_bp.route('/tenders/<int:tender_id>/edit', methods=['GET', 'POST'])
@login_required
@supervisor_or_buyer_required
def tender_edit(tender_id):
    tender = db.session.get(Tender, tender_id)
    if not tender:
        abort(404)

    if not tender.can_edit():
        flash('答疑时间已截止，无法修改招标', 'danger')
        return redirect(url_for('tenders.tender_detail', tender_id=tender.id))

    approved_bidders = User.query.filter_by(role='bidder', reg_status='approved', is_disabled=False)\
        .order_by(User.bidder_company_name).all()
    selected_ids = [ab.bidder_id for ab in tender.allowed_bidders]
    is_public = len(selected_ids) == 0
    projects = Project.query.filter_by(is_active=True).order_by(Project.created_at.desc()).all()

    if request.method == 'POST':
        title = request.form.get('title', '').strip()
        content = request.form.get('content', '').strip()
        open_date = request.form.get('open_date', '').strip()
        open_time_str = request.form.get('open_time', '').strip()
        qa_date = request.form.get('qa_date', '').strip()
        qa_time_str = request.form.get('qa_time', '').strip()
        csrf = request.form.get('csrf_token')

        if csrf != session.get('csrf_token'):
            flash('CSRF令牌验证失败', 'danger')
            return render_template('tender_edit.html', tender=tender, approved_bidders=approved_bidders, selected_ids=selected_ids, is_public=is_public, projects=projects)

        errors = []
        if not title:
            errors.append('请输入招标标题')
        if not content:
            errors.append('请输入招标正文')
        if not open_date:
            errors.append('请选择开标日期')
        if not open_time_str:
            errors.append('请选择开标时间')
        if not qa_date:
            errors.append('请选择答疑结束日期')
        if not qa_time_str:
            errors.append('请选择答疑结束时间')

        if errors:
            for e in errors:
                flash(e, 'danger')
            return render_template('tender_edit.html', tender=tender, approved_bidders=approved_bidders, selected_ids=selected_ids, is_public=is_public, projects=projects)

        try:
            open_time = datetime_from_input(f"{open_date} {open_time_str}")
            if open_time <= utc8now():
                flash('开标时间必须在当前时间之后', 'danger')
                return render_template('tender_edit.html', tender=tender, approved_bidders=approved_bidders, selected_ids=selected_ids, is_public=is_public, projects=projects)
        except (ValueError, TypeError):
            flash('开标时间格式不正确', 'danger')
            return render_template('tender_edit.html', tender=tender, approved_bidders=approved_bidders, selected_ids=selected_ids, is_public=is_public, projects=projects)

        try:
            qa_end_time = datetime_from_input(f"{qa_date} {qa_time_str}")
        except (ValueError, TypeError):
            flash('答疑结束时间格式不正确', 'danger')
            return render_template('tender_edit.html', tender=tender, approved_bidders=approved_bidders, selected_ids=selected_ids, is_public=is_public, projects=projects)

        if open_time < qa_end_time:
            flash('开标时间不得早于答疑结束时间', 'danger')
            return render_template('tender_edit.html', tender=tender, approved_bidders=approved_bidders, selected_ids=selected_ids, is_public=is_public, projects=projects)

        is_public = request.form.get('public_bidding') == 'on'
        selected_bidders = request.form.getlist('allowed_bidders')
        if not is_public and not selected_bidders:
            flash('请至少选择一个可投标单位，或勾选公开招标', 'danger')
            return render_template('tender_edit.html', tender=tender, approved_bidders=approved_bidders, selected_ids=selected_ids, is_public=is_public, projects=projects)

        project_id = request.form.get('project_id', type=int)

        # Collect changes before updating
        changes = {}
        if tender.title != title:
            changes['标题'] = {'旧': tender.title, '新': title}
        if tender.content != content:
            old_preview = tender.content[:100] + ('…' if len(tender.content) > 100 else '')
            new_preview = content[:100] + ('…' if len(content) > 100 else '')
            changes['正文'] = {'旧': old_preview, '新': new_preview}
        if tender.open_time.strftime('%Y-%m-%d %H:%M') != open_time.strftime('%Y-%m-%d %H:%M'):
            changes['开标时间'] = {'旧': tender.open_time.strftime('%Y-%m-%d %H:%M'), '新': open_time.strftime('%Y-%m-%d %H:%M')}
        if tender.qa_end_time.strftime('%Y-%m-%d %H:%M') != qa_end_time.strftime('%Y-%m-%d %H:%M'):
            changes['答疑结束时间'] = {'旧': tender.qa_end_time.strftime('%Y-%m-%d %H:%M'), '新': qa_end_time.strftime('%Y-%m-%d %H:%M')}

        tender.title = title
        tender.content = content
        tender.qa_end_time = qa_end_time
        tender.open_time = open_time
        tender.project_id = project_id or None
        tender.updated_at = utc8now()

        # Handle new attachments and track them
        existing_att_names = [a.original_name for a in tender.attachments.all()]
        new_attachments = []
        files = request.files.getlist('attachments')
        upload_dir = os.path.join(current_app.config['UPLOAD_FOLDER'], 'tender_attachments')
        os.makedirs(upload_dir, exist_ok=True)

        for f in files:
            if f and f.filename:
                if not allowed_file(f.filename):
                    flash(f'文件 "{f.filename}" 类型不被允许，已跳过', 'warning')
                    continue
                fname = unique_filename(f.filename)
                fpath = os.path.join(upload_dir, fname)
                f.save(fpath)
                attachment = TenderAttachment(
                    tender_id=tender.id,
                    file_path=os.path.join('tender_attachments', fname),
                    original_name=f.filename
                )
                db.session.add(attachment)
                new_attachments.append(f.filename)

        if new_attachments:
            old_names = '、'.join(existing_att_names) if existing_att_names else '无'
            changes['附件'] = {
                '旧': old_names,
                '新': '、'.join(new_attachments)
            }

        if changes:
            log = TenderLog(
                tender_id=tender.id,
                operator_id=current_user.id,
                action='edit',
                changes=json.dumps(changes, ensure_ascii=False)
            )
            db.session.add(log)

        # Update allowed bidders
        db.session.query(TenderAllowedBidder).filter_by(tender_id=tender.id).delete()
        if not is_public:
            for bidder_id in selected_bidders:
                if bidder_id.isdigit():
                    db.session.add(TenderAllowedBidder(tender_id=tender.id, bidder_id=int(bidder_id)))

        db.session.commit()
        flash('招标信息修改成功', 'success')
        return redirect(url_for('tenders.tender_detail', tender_id=tender.id))

    return render_template('tender_edit.html', tender=tender, approved_bidders=approved_bidders, selected_ids=selected_ids, is_public=is_public, projects=projects)


# ------- 删除招标 -------

@tenders_bp.route('/tenders/<int:tender_id>/delete', methods=['POST'])
@login_required
@supervisor_or_buyer_required
def tender_delete(tender_id):
    if request.form.get('csrf_token') != session.get('csrf_token'):
        abort(403)

    tender = db.session.get(Tender, tender_id)
    if not tender:
        abort(404)

    if not tender.can_edit() and current_user.role != 'supervisor':
        flash('答疑时间已截止，无法删除', 'danger')
        return redirect(url_for('tenders.tender_detail', tender_id=tender.id))

    # Delete attachments
    for att in tender.attachments:
        fpath = os.path.join(current_app.config['UPLOAD_FOLDER'], att.file_path)
        if os.path.exists(fpath):
            os.remove(fpath)
        db.session.delete(att)

    # Delete bids and their attachments
    for bid in tender.bids:
        for batt in bid.attachments:
            fpath = os.path.join(current_app.config['UPLOAD_FOLDER'], batt.file_path)
            if os.path.exists(fpath):
                os.remove(fpath)
            db.session.delete(batt)
        db.session.delete(bid)

    db.session.delete(tender)
    db.session.commit()
    flash('招标已删除', 'success')
    return redirect(url_for('tenders.index'))


# ------- 开标 -------

@tenders_bp.route('/tenders/<int:tender_id>/open', methods=['POST'])
@login_required
@supervisor_required
def tender_open(tender_id):
    if request.form.get('csrf_token') != session.get('csrf_token'):
        abort(403)

    tender = db.session.get(Tender, tender_id)
    if not tender:
        abort(404)

    if tender.is_opened:
        flash('该招标已开标', 'warning')
        return redirect(url_for('tenders.tender_detail', tender_id=tender.id))

    if tender.winner_announced:
        flash('已公布中标，无法开标', 'warning')
        return redirect(url_for('tenders.tender_detail', tender_id=tender.id))

    if utc8now() < tender.open_time:
        flash('未到开标时间，无法开标', 'danger')
        return redirect(url_for('tenders.tender_detail', tender_id=tender.id))

    tender.is_opened = True
    db.session.commit()
    flash('开标成功，现在可以查看所有有效投标内容', 'success')
    return redirect(url_for('tenders.tender_detail', tender_id=tender.id))


# ------- 设置中标 -------

@tenders_bp.route('/tenders/<int:tender_id>/set_winner/<int:bidder_id>', methods=['POST'])
@login_required
@supervisor_or_buyer_required
def set_winner(tender_id, bidder_id):
    if request.form.get('csrf_token') != session.get('csrf_token'):
        abort(403)

    tender = db.session.get(Tender, tender_id)
    if not tender:
        abort(404)

    if not tender.is_opened:
        flash('请先开标', 'danger')
        return redirect(url_for('tenders.tender_detail', tender_id=tender.id))

    if tender.winner_announced:
        flash('已公布中标，无法更改', 'danger')
        return redirect(url_for('tenders.tender_detail', tender_id=tender.id))

    bidder = db.session.get(User, bidder_id)
    if not bidder or bidder.role != 'bidder':
        abort(404)

    # Verify bidder has an effective bid on this tender
    bid = Bid.query.filter_by(
        tender_id=tender_id,
        bidder_id=bidder_id,
        is_withdrawn=False,
        is_invalid_by_admin=False
    ).first()

    if not bid:
        flash('该投标单位没有有效投标', 'danger')
        return redirect(url_for('tenders.view_bids', tender_id=tender.id))

    tender.winner_id = bidder_id
    db.session.commit()
    flash(f'已设置 "{bidder.bidder_company_name}" 为中标单位', 'success')
    return redirect(url_for('tenders.view_bids', tender_id=tender.id))


# ------- 公布中标 -------

@tenders_bp.route('/tenders/<int:tender_id>/announce_winner', methods=['POST'])
@login_required
@supervisor_or_buyer_required
def announce_winner(tender_id):
    if request.form.get('csrf_token') != session.get('csrf_token'):
        abort(403)

    tender = db.session.get(Tender, tender_id)
    if not tender:
        abort(404)

    if not tender.is_opened:
        flash('请先开标', 'danger')
        return redirect(url_for('tenders.tender_detail', tender_id=tender.id))

    if tender.winner_announced:
        flash('已公布中标', 'warning')
        return redirect(url_for('tenders.tender_detail', tender_id=tender.id))

    if not tender.winner_id:
        flash('请先设置中标单位', 'danger')
        return redirect(url_for('tenders.view_bids', tender_id=tender.id))

    tender.winner_announced = True
    db.session.commit()
    winner = db.session.get(User, tender.winner_id)
    flash(f'已公布中标单位：{winner.bidder_company_name}', 'success')
    return redirect(url_for('tenders.tender_detail', tender_id=tender.id))


# ------- 附件下载 -------

@tenders_bp.route('/download/tender/<int:file_id>')
def download_tender_attachment(file_id):
    attachment = db.session.get(TenderAttachment, file_id)
    if not attachment:
        abort(404)

    file_path = os.path.join(current_app.config['UPLOAD_FOLDER'], attachment.file_path)
    if not os.path.exists(file_path):
        abort(404)

    return send_file(file_path, download_name=attachment.original_name, as_attachment=True)


@tenders_bp.route('/download/bid/<int:file_id>')
def download_bid_attachment(file_id):
    attachment = db.session.get(BidAttachment, file_id)
    if not attachment:
        abort(404)

    bid = db.session.get(Bid, attachment.bid_id)
    if not bid:
        abort(404)

    if not bid.is_effective():
        abort(403)

    tender = db.session.get(Tender, bid.tender_id)
    if not tender:
        abort(404)

    # 开标前，任何人无权下载投标附件
    if not tender.is_opened:
        abort(403)

    if current_user.is_authenticated and current_user.role in ('supervisor', 'buyer'):
        pass  # 已开标，管理员可下载
    elif current_user.is_authenticated and current_user.role == 'bidder':
        if current_user.id != bid.bidder_id:
            abort(403)
    else:
        abort(403)

    file_path = os.path.join(current_app.config['UPLOAD_FOLDER'], attachment.file_path)
    if not os.path.exists(file_path):
        abort(404)

    return send_file(file_path, download_name=attachment.original_name, as_attachment=True)


# ------- 查看有效投标列表 (开标后) -------

@tenders_bp.route('/tenders/<int:tender_id>/bids')
@login_required
@supervisor_or_buyer_required
def view_bids(tender_id):
    tender = db.session.get(Tender, tender_id)
    if not tender:
        abort(404)

    if not tender.is_opened:
        flash('开标后方可查看投标内容', 'danger')
        return redirect(url_for('tenders.tender_detail', tender_id=tender.id))

    bids = Bid.query.filter_by(
        tender_id=tender_id,
        is_withdrawn=False,
        is_invalid_by_admin=False
    ).order_by(Bid.created_at).all()

    # Load all revisions for these bids (eager)
    bid_ids = [b.id for b in bids]
    all_revisions = BidRevision.query.options(
        db.joinedload(BidRevision.modifier)
    ).filter(BidRevision.bid_id.in_(bid_ids)).order_by(BidRevision.created_at).all() if bid_ids else []
    revisions_by_bid = {}
    for rev in all_revisions:
        revisions_by_bid.setdefault(rev.bid_id, []).append(rev)

    return render_template('bids_list.html', tender=tender, bids=bids, revisions_by_bid=revisions_by_bid)


# ------- 招标修改记录 (主管专用) -------

@tenders_bp.route('/tenders/<int:tender_id>/logs')
@login_required
def tender_logs(tender_id):
    if current_user.role != 'supervisor':
        abort(403)

    tender = db.session.get(Tender, tender_id)
    if not tender:
        abort(404)

    logs = TenderLog.query.filter_by(tender_id=tender_id)\
        .order_by(TenderLog.created_at.desc()).all()
    return render_template('tender_logs.html', tender=tender, logs=logs)


# ------- Helper -------

def datetime_from_input(input_str):
    """Parse datetime-local input to UTC+8 datetime."""
    from datetime import datetime as dt
    # Support both "YYYY-MM-DDTHH:MM" and "YYYY-MM-DDTHH:MM:SS" formats
    input_str = input_str.replace('T', ' ')
    if ':' in input_str and input_str.count(':') == 1:
        input_str += ':00'
    return dt.strptime(input_str, '%Y-%m-%d %H:%M:%S')
