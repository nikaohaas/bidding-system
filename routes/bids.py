import os
from flask import (Blueprint, render_template, request, redirect, url_for,
                   flash, session, abort, current_app)
from flask_login import login_required, current_user
from models import db, Tender, Bid, BidRevision, BidAttachment, allowed_file, unique_filename, utc8now
from routes import bidder_required

bids_bp = Blueprint('bids', __name__)


# ------- 投标 / 修改投标 -------

@bids_bp.route('/tenders/<int:tender_id>/bid', methods=['GET', 'POST'])
@login_required
@bidder_required
def bid_form(tender_id):
    tender = db.session.get(Tender, tender_id)
    if not tender:
        abort(404)

    if not tender.is_bidding_open:
        if tender.is_opened:
            flash('该招标已开标，无法投标', 'danger')
        elif tender.winner_announced:
            flash('该招标已公布中标，无法投标', 'danger')
        else:
            flash('投标已截止，无法投标', 'danger')
        return redirect(url_for('tenders.tender_detail', tender_id=tender.id))

    # Check current user is not disabled
    if current_user.is_disabled:
        abort(403)

    # Check if bidder is allowed to bid on this tender
    if not tender.is_bidder_allowed(current_user.id):
        flash('您不在该招标的可投标单位名单中，无法投标', 'danger')
        return redirect(url_for('tenders.tender_detail', tender_id=tender.id))

    # Find existing bid
    existing_bid = Bid.query.filter_by(
        tender_id=tender_id,
        bidder_id=current_user.id,
        is_withdrawn=False,
        is_invalid_by_admin=False
    ).first()

    revisions = []
    if existing_bid:
        revisions = BidRevision.query.options(
            db.joinedload(BidRevision.modifier)
        ).filter_by(bid_id=existing_bid.id).order_by(BidRevision.created_at).all()

    if request.method == 'POST':
        content = request.form.get('supplement_content', '').strip()
        csrf = request.form.get('csrf_token')

        if csrf != session.get('csrf_token'):
            flash('CSRF令牌验证失败', 'danger')
            return render_template('bid_form.html', tender=tender, existing_bid=existing_bid, revisions=revisions)

        is_new = False
        rev = None
        if existing_bid:
            if content:
                rev = BidRevision(bid_id=existing_bid.id, content=content, created_by=current_user.id)
                db.session.add(rev)
                db.session.flush()
            existing_bid.updated_at = utc8now()
            bid = existing_bid
        else:
            if not content:
                flash('请填写投标说明', 'danger')
                return render_template('bid_form.html', tender=tender, existing_bid=existing_bid, revisions=revisions)
            bid = Bid(
                tender_id=tender_id,
                bidder_id=current_user.id,
                content=content
            )
            db.session.add(bid)
            db.session.flush()
            is_new = True

        # Handle uploaded files (link to revision if applicable)
        files = request.files.getlist('attachments')
        upload_dir = os.path.join(current_app.config['UPLOAD_FOLDER'], 'bid_attachments')
        os.makedirs(upload_dir, exist_ok=True)

        for f in files:
            if f and f.filename:
                if not allowed_file(f.filename):
                    flash(f'文件 "{f.filename}" 类型不被允许，已跳过', 'warning')
                    continue
                fname = unique_filename(f.filename)
                fpath = os.path.join(upload_dir, fname)
                f.save(fpath)
                attachment = BidAttachment(
                    bid_id=bid.id,
                    revision_id=rev.id if rev else None,
                    file_path=os.path.join('bid_attachments', fname),
                    original_name=f.filename
                )
                db.session.add(attachment)

        if is_new:
            tender.bid_count = (tender.bid_count or 0) + 1

        db.session.commit()
        flash('投标成功' if is_new else '投标已更新', 'success')
        return redirect(url_for('tenders.tender_detail', tender_id=tender.id))

    return render_template('bid_form.html', tender=tender, existing_bid=existing_bid, revisions=revisions)


# ------- 撤回投标 -------

@bids_bp.route('/tenders/<int:tender_id>/withdraw_bid', methods=['POST'])
@login_required
@bidder_required
def withdraw_bid(tender_id):
    if request.form.get('csrf_token') != session.get('csrf_token'):
        abort(403)

    tender = db.session.get(Tender, tender_id)
    if not tender:
        abort(404)

    if not tender.is_bidding_open:
        flash('已过投标截止时间或已开标，无法撤回', 'danger')
        return redirect(url_for('tenders.tender_detail', tender_id=tender.id))

    bid = Bid.query.filter_by(
        tender_id=tender_id,
        bidder_id=current_user.id,
        is_withdrawn=False,
        is_invalid_by_admin=False
    ).first()

    if not bid:
        flash('未找到有效的投标记录', 'danger')
        return redirect(url_for('tenders.tender_detail', tender_id=tender.id))

    bid.is_withdrawn = True
    if tender.bid_count > 0:
        tender.bid_count -= 1
    db.session.commit()
    flash('投标已撤回', 'success')
    return redirect(url_for('tenders.tender_detail', tender_id=tender.id))


# ------- 查看自己的投标 -------

@bids_bp.route('/tenders/<int:tender_id>/my_bid')
@login_required
@bidder_required
def my_bid(tender_id):
    tender = db.session.get(Tender, tender_id)
    if not tender:
        abort(404)

    bid = Bid.query.filter_by(
        tender_id=tender_id,
        bidder_id=current_user.id
    ).first()

    if not bid:
        flash('您还没有对该招标进行投标', 'warning')
        return redirect(url_for('tenders.tender_detail', tender_id=tender.id))

    revisions = BidRevision.query.options(
        db.joinedload(BidRevision.modifier)
    ).filter_by(bid_id=bid.id).order_by(BidRevision.created_at).all()

    # If bid is not effective (invalided by admin), show a message
    if not bid.is_effective():
        if bid.is_withdrawn:
            flash('您的投标已撤回', 'warning')
        elif bid.is_invalid_by_admin:
            flash('您的投标因账户被禁用已作废', 'warning')
        return render_template('my_bid.html', tender=tender, bid=bid, revisions=revisions)

    return render_template('my_bid.html', tender=tender, bid=bid, revisions=revisions)
