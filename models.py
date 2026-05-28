import os
import uuid
from datetime import datetime, timezone, timedelta
from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin

db = SQLAlchemy()

UTC8 = timezone(timedelta(hours=8))


def utc8now():
    return datetime.now(UTC8).replace(tzinfo=None)


ALLOWED_EXTENSIONS = {'pdf', 'doc', 'docx', 'zip', 'rar', 'jpg', 'png', 'xls', 'xlsx'}
MAX_FILE_SIZE = 20 * 1024 * 1024  # 20MB


def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def unique_filename(original_name):
    ext = original_name.rsplit('.', 1)[1].lower() if '.' in original_name else ''
    return f"{uuid.uuid4().hex}.{ext}" if ext else uuid.uuid4().hex


class Project(db.Model):
    __tablename__ = 'projects'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, default='')
    created_by = db.Column(db.Integer, db.ForeignKey('users.id'))
    created_at = db.Column(db.DateTime, default=utc8now)
    is_active = db.Column(db.Boolean, default=True)

    creator = db.relationship('User', foreign_keys=[created_by], lazy=True)
    tenders = db.relationship('Tender', back_populates='project', lazy='dynamic')

    def __str__(self):
        return self.name


class User(UserMixin, db.Model):
    __tablename__ = 'users'

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(20), nullable=False)  # supervisor, buyer, bidder
    is_disabled = db.Column(db.Boolean, default=False)
    disabled_reason = db.Column(db.String(200))
    must_change_password = db.Column(db.Boolean, default=False)

    name = db.Column(db.String(100))  # real name (for buyer/supervisor)

    # Bidder-specific
    bidder_company_name = db.Column(db.String(200))
    bidder_code = db.Column(db.String(50))
    contact_person = db.Column(db.String(100))
    phone = db.Column(db.String(20))
    email = db.Column(db.String(100))
    reg_status = db.Column(db.String(20), default='pending')  # pending, approved, rejected

    created_at = db.Column(db.DateTime, default=utc8now)

    @property
    def is_active(self):
        if self.role == 'bidder':
            return not self.is_disabled and self.reg_status == 'approved'
        return not self.is_disabled

    def set_password(self, password):
        from werkzeug.security import generate_password_hash
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        from werkzeug.security import check_password_hash
        return check_password_hash(self.password_hash, password)

    @property
    def display_name(self):
        if self.name:
            return self.name
        if self.role == 'bidder':
            return self.bidder_company_name or self.username
        return {'supervisor': '招采主管', 'buyer': '招采员'}.get(self.role, self.username)

    @property
    def role_display(self):
        return {'supervisor': '招采主管', 'buyer': '招采员', 'bidder': '投标单位'}.get(self.role, self.role)


class Tender(db.Model):
    __tablename__ = 'tenders'

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    content = db.Column(db.Text, nullable=False)
    project_id = db.Column(db.Integer, db.ForeignKey('projects.id'), nullable=True)
    qa_end_time = db.Column(db.DateTime, nullable=False)  # 答疑结束时间
    open_time = db.Column(db.DateTime, nullable=False)
    is_opened = db.Column(db.Boolean, default=False)
    winner_id = db.Column(db.Integer, db.ForeignKey('users.id'))
    winner_announced = db.Column(db.Boolean, default=False)
    created_by = db.Column(db.Integer, db.ForeignKey('users.id'))
    created_at = db.Column(db.DateTime, default=utc8now)
    updated_at = db.Column(db.DateTime, default=utc8now, onupdate=utc8now)
    bid_count = db.Column(db.Integer, default=0)

    attachments = db.relationship('TenderAttachment', backref='tender', lazy='dynamic')
    bids = db.relationship('Bid', backref='tender', lazy='dynamic', cascade='all, delete-orphan')
    winner = db.relationship('User', foreign_keys=[winner_id], lazy=True)
    creator = db.relationship('User', foreign_keys=[created_by], lazy=True)
    project = db.relationship('Project', foreign_keys=[project_id], lazy=True, back_populates='tenders')
    allowed_bidders = db.relationship('TenderAllowedBidder', lazy='dynamic',
                                       cascade='all, delete-orphan')

    def get_allowed_bidder_ids(self):
        return [ab.bidder_id for ab in self.allowed_bidders]

    def is_bidder_allowed(self, bidder_id):
        """Check if a bidder is allowed. If no allowed list set, all approved bidders are allowed."""
        allowed_list = self.allowed_bidders.all()
        if not allowed_list:
            return True
        return any(ab.bidder_id == bidder_id for ab in allowed_list)

    def can_edit(self):
        return not self.is_opened and not self.winner_announced and utc8now() < self.qa_end_time

    @property
    def is_in_qa_period(self):
        if not self.qa_end_time:
            return False
        return not self.is_opened and not self.winner_announced and utc8now() < self.qa_end_time

    @property
    def is_bidding_open(self):
        if not self.qa_end_time:
            return False
        return not self.is_opened and not self.winner_announced and utc8now() >= self.qa_end_time and utc8now() < self.open_time

    def is_lapsed(self):
        """Open time passed with no bids."""
        return self.bid_count == 0 and not self.is_opened and not self.winner_announced and utc8now() >= self.open_time

    def status_display(self):
        if self.winner_announced:
            return '已公布中标'
        if self.is_opened:
            return '已开标'
        if self.is_lapsed():
            return '流标'
        return '未开标'

    def status_class(self):
        if self.winner_announced:
            return 'success'
        if self.is_opened:
            return 'info'
        if self.is_lapsed():
            return 'secondary'
        return 'warning'


class TenderAttachment(db.Model):
    __tablename__ = 'tender_attachments'

    id = db.Column(db.Integer, primary_key=True)
    tender_id = db.Column(db.Integer, db.ForeignKey('tenders.id'), nullable=False)
    file_path = db.Column(db.String(500), nullable=False)
    original_name = db.Column(db.String(200), nullable=False)
    uploaded_at = db.Column(db.DateTime, default=utc8now)


class Bid(db.Model):
    __tablename__ = 'bids'

    id = db.Column(db.Integer, primary_key=True)
    tender_id = db.Column(db.Integer, db.ForeignKey('tenders.id'), nullable=False)
    bidder_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    content = db.Column(db.Text, nullable=False)  # original content
    created_at = db.Column(db.DateTime, default=utc8now)
    updated_at = db.Column(db.DateTime, default=utc8now, onupdate=utc8now)
    is_withdrawn = db.Column(db.Boolean, default=False)
    is_invalid_by_admin = db.Column(db.Boolean, default=False)

    attachments = db.relationship('BidAttachment', backref='bid', lazy='dynamic')
    bidder = db.relationship('User', foreign_keys=[bidder_id], lazy=True)
    revisions = db.relationship('BidRevision', backref='bid', lazy='dynamic',
                                order_by='BidRevision.created_at')

    def is_effective(self):
        return not self.is_withdrawn and not self.is_invalid_by_admin

    def status_display(self):
        if self.is_withdrawn:
            return '已撤回'
        if self.is_invalid_by_admin:
            return '已作废'
        return '有效'

    @property
    def last_modifier(self):
        rev = self.revisions.order_by(BidRevision.created_at.desc()).first()
        return rev.modifier if rev else None

    @property
    def last_modified_at(self):
        rev = self.revisions.order_by(BidRevision.created_at.desc()).first()
        return rev.created_at if rev else None


class BidRevision(db.Model):
    """Each modification to a bid is recorded as a revision."""
    __tablename__ = 'bid_revisions'

    id = db.Column(db.Integer, primary_key=True)
    bid_id = db.Column(db.Integer, db.ForeignKey('bids.id'), nullable=False)
    content = db.Column(db.Text, nullable=False)  # new content added in this revision
    created_at = db.Column(db.DateTime, default=utc8now)
    created_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)

    modifier = db.relationship('User', foreign_keys=[created_by], lazy=True)


class Setting(db.Model):
    """System settings key-value store."""
    __tablename__ = 'settings'

    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(100), unique=True, nullable=False)
    value = db.Column(db.String(500), default='')
    updated_at = db.Column(db.DateTime, default=utc8now, onupdate=utc8now)

    @classmethod
    def get(cls, key, default=''):
        s = cls.query.filter_by(key=key).first()
        return s.value if s else default


class TenderLog(db.Model):
    """Tender edit history."""
    __tablename__ = 'tender_logs'

    id = db.Column(db.Integer, primary_key=True)
    tender_id = db.Column(db.Integer, db.ForeignKey('tenders.id'), nullable=False)
    operator_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    action = db.Column(db.String(50), nullable=False)  # 'edit'
    changes = db.Column(db.Text, nullable=False)  # JSON string
    created_at = db.Column(db.DateTime, default=utc8now)

    tender = db.relationship('Tender', foreign_keys=[tender_id], lazy=True)
    operator = db.relationship('User', foreign_keys=[operator_id], lazy=True)


class TenderAllowedBidder(db.Model):
    """Many-to-many: which bidders are allowed to bid on which tenders."""
    __tablename__ = 'tender_allowed_bidders'

    id = db.Column(db.Integer, primary_key=True)
    tender_id = db.Column(db.Integer, db.ForeignKey('tenders.id'), nullable=False)
    bidder_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)

    bidder = db.relationship('User', foreign_keys=[bidder_id], lazy=True)

    __table_args__ = (db.UniqueConstraint('tender_id', 'bidder_id'),)


class BidAttachment(db.Model):
    __tablename__ = 'bid_attachments'

    id = db.Column(db.Integer, primary_key=True)
    bid_id = db.Column(db.Integer, db.ForeignKey('bids.id'), nullable=False)
    revision_id = db.Column(db.Integer, db.ForeignKey('bid_revisions.id'), nullable=True)
    file_path = db.Column(db.String(500), nullable=False)
    original_name = db.Column(db.String(200), nullable=False)
    uploaded_at = db.Column(db.DateTime, default=utc8now)

    revision = db.relationship('BidRevision', backref='attachments', lazy=True)
