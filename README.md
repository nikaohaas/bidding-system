# 德盛城招标采购系统

**Deshengcheng Bidding & Procurement System**

> 基于 Flask 的全流程电子招标采购管理平台，覆盖招标发布、投标响应、在线开标、智能定标及中标公布的全生命周期管理。提供严格的角色权限体系与数据安全机制，适用于政府采购、企业采购、工程招标等场景。

---

## 📋 目录

1. [系统概述](#-系统概述)
2. [角色权限](#-角色权限)
3. [核心功能](#-核心功能)
4. [招标状态机](#-招标状态机)
5. [技术架构](#-技术架构)
6. [快速部署](#-快速部署)
7. [项目结构](#-项目结构)
8. [数据模型](#-数据模型)
9. [安全体系](#-安全体系)
10. [外部访问](#-外部访问)
11. [依赖清单](#-依赖清单)

---

## 🏗 系统概述

**德盛城招标采购系统** 是一套面向招采主管（supervisor）、招采员（buyer）与投标单位（bidder）三端角色的 B/S 架构电子招采平台。系统采用 **Monolithic Flask Blueprint** 架构，以 SQLite 为数据引擎，支持 **PyInstaller 单文件打包**，开箱即用，无需外部数据库或复杂部署。

| 特性 | 说明 |
|------|------|
| 架构模式 | Flask App Factory + Blueprint 模块化路由 |
| 部署形态 | 单进程 Web Server（0.0.0.0:8000），支持 PyInstaller 打包为独立 exe |
| 数据库 | SQLite 文件数据库，自建自管 |
| 时区 | UTC+8（北京时间），全程无时区转换差异 |
| 启动方式 | 运行即自动初始化 DB、上传目录、管理员账户，自动打开浏览器 |

---

## 👥 角色权限

系统通过 route-level decorator 实现精准的 **Role-Based Access Control（RBAC）**：

| 角色 | 标识 | 描述 | 核心权限 |
|------|------|------|---------|
| **招采主管** | `supervisor` | 系统超级管理员，拥有全部操作权限 | 用户管理、投标单位审核、开标与定标、系统设置、项目管理 |
| **招采员** | `buyer` | 采购经办人，负责招标日常操作 | 招标发布与编辑、开标后查看投标清单 |
| **投标单位** | `bidder` | 供应商/投标方，参与投标流程 | 自注册、在线投标与撤回、查看本公司投标记录 |

> 权限控制由 `routes/__init__.py` 中的三个装饰器实现：`supervisor_required`、`supervisor_or_buyer_required`、`bidder_required`，未授权访问返回 HTTP 403。

---

## 🔧 核心功能

### 招标管理
- **招标发布**：创建招标公告，关联项目分类，上传附件
- **答疑期管理**：设定答疑截止时间，答疑期内可修改招标内容
- **投标期控制**：设定投标截止时间（=开标时间），过期自动锁定
- **招标编辑日志**：`TenderLog` 模型记录每次修改的历史快照

### 投标管理
- **在线投标**：投标单位在线提交投标文件与正文
- **补充投标**：通过 `BidRevision` 机制支持投标后的补充提交
- **投标撤回**：开标前投标单位可撤回自己的投标

### 开标与定标
- **手动开标**：开标行为由管理员主动触发（不自动执行）
- **自动流标**：开标时有效投标数为 0，系统自动标记为流标状态
- **定标与公布**：选择中标单位 → 公布中标结果

### 投标单位管理
- **自注册机制**：投标单位在线注册，提交企业信息（统一社会信用代码、联系人等）
- **注册审核**：招采主管审核注册申请（approved / rejected）
- **账户管控**：支持禁用账户并记录原因，支持限制性招标白名单

### 系统管理
- **项目管理**：采购项目分类管理（`Project` 模型）
- **用户管理**：招采员账户的创建与维护（仅 supervisor）
- **系统设置**：系统名称、公告等全局键值对配置

---

## 🔄 招标状态机

招标项（`Tender`）在生命周期内经历以下状态流转：

```
发布招标公告
      │
      ▼
┌─────────────────────┐
│    答疑期            │  ← can_edit() = True
│  (now < qa_end_time) │
└─────────┬───────────┘
          │ qa_end_time 到达
          ▼
┌─────────────────────┐
│    投标期            │  ← is_bidding_open = True
│  (qa ≤ now < open)  │
└─────────┬───────────┘
          │ 管理员点击"立即开标"
          ▼
┌─────────────────────────────────────────┐
│           开标                           │
│  (is_opened = True)                     │
│                                         │
│  ├── 有效投标 > 0 → 查看投标列表         │
│  │        ↓                             │
│  │    选择中标单位 → 公布中标结果         │
│  │        ↓                             │
│  │     completed                         │
│  │                                       │
│  └── 有效投标 = 0 → 自动流标             │
│          ↓                               │
│       is_lapsed() = True                 │
└─────────────────────────────────────────┘
```

**关键状态属性 / 方法：**

| 方法 | 返回 | 逻辑条件 |
|------|------|---------|
| `can_edit()` | `bool` | `¬is_opened ∧ ¬winner_announced ∧ now < qa_end_time` |
| `is_in_qa_period` | `bool` | 同上 |
| `is_bidding_open` | `bool` | `¬is_opened ∧ ¬winner_announced ∧ now ≥ qa_end_time ∧ now < open_time` |
| `is_lapsed()` | `bool` | `bid_count = 0 ∧ ¬is_opened ∧ ¬winner_announced ∧ now ≥ open_time` |
| `is_bidder_allowed(id)` | `bool` | `allowed_bidders` 为空则公开招标，否则检查白名单 |

---

## 🧱 技术架构

| 层级 | 技术选型 | 版本 |
|------|---------|------|
| **Web Framework** | Flask | 3.1.3 |
| **ORM** | SQLAlchemy via Flask-SQLAlchemy | 3.1.1 |
| **Auth** | Flask-Login + 自定义 CSRF Token | 0.6.3 |
| **Password Hashing** | Werkzeug（`generate_password_hash` / `check_password_hash`）| 3.1.3 |
| **Frontend** | Bootstrap 5.3 + Bootstrap Icons 1.11 + Inter Font（CDN） | — |
| **Styling** | 自定义 CSS（`style.css`, ~1,445 行，CSS Custom Properties）| — |
| **Templating** | Jinja2（18 个模板文件） | — |
| **Database** | SQLite（文件：`bidding.db`，位于应用同级目录） | — |
| **Packaging** | PyInstaller（Windows 单文件 exe） | — |
| **Tunneling** | ngrok（内置二进制，可选启用） | — |

### 架构特征

- **Monolithic Blueprint Pattern**：四大 Flask Blueprint（auth / admin / tenders / bids）按业务域拆分
- **Per-Session CSRF**：手动实现 Session-based CSRF Token 机制，每次提交后刷新
- **PyInstaller Path Helper**：通过 `get_app_path()` / `get_resource_path()` 处理 exe 与开发模式的双路径

---

## 🚀 快速部署

### 开发环境

```bash
# 克隆仓库
git clone https://github.com/nikaohaas/bidding-system.git
cd bidding-system

# 安装依赖
pip install --no-cache-dir -r requirements.txt

# 启动服务（自动初始化数据库与管理员账户）
python app.py
```

服务将运行于 **http://0.0.0.0:8000**，启动后自动打开浏览器。

> **首次启动自动执行：**
> 1. 创建 SQLite 数据库文件 `bidding.db`
> 2. 创建 `uploads/tender_attachments/` 和 `uploads/bid_attachments/` 目录
> 3. 创建默认管理员账户 `admin / admin123`
> 4. 打开浏览器并进入首页

### 生产部署（PyInstaller 打包）

```bash
pip install pyinstaller
pyinstaller "德盛城招标采购系统.spec"
```

产物：`dist/德盛城招标采购系统.exe` — 独立可执行文件，复制到任意 Windows 机器即可运行。

### 默认账户

| 用户名 | 密码 | 角色 | 备注 |
|--------|------|------|------|
| `admin` | `admin123` | `supervisor`（招采主管） | ⚠ 首次登录后强制修改密码 |

---

## 📁 项目结构

```
德盛城招标采购系统/
│
├── app.py                         # Application entry point (Flask App Factory)
├── models.py                      # SQLAlchemy data models (10 entities)
├── requirements.txt               # Python dependencies
├── 德盛城招标采购系统.spec        # PyInstaller spec (primary)
├── 招标采购系统.spec              # PyInstaller spec (alternate)
│
├── routes/                        # Flask Blueprints
│   ├── __init__.py                # Role-based decorators
│   ├── auth.py                    # Authentication (/auth/*)
│   ├── admin.py                   # Administration (/admin/*)
│   ├── tenders.py                 # Tender CRUD (/, /tenders/*)
│   └── bids.py                    # Bid management (/tenders/*/bid*)
│
├── templates/                     # Jinja2 templates (18 files)
│   ├── base.html                  # Base layout (Bootstrap 5.3, navbar, flash)
│   ├── index.html                 # Homepage — tender listing with filter/search/pagination
│   ├── login.html                 # Login page
│   ├── register.html              # Bidder self-registration
│   ├── change_password.html       # Profile / password change
│   ├── tender_detail.html         # Tender detail with sidebar actions
│   ├── tender_create.html         # Create tender form
│   ├── tender_edit.html           # Edit tender form
│   ├── tender_logs.html           # Edit history timeline
│   ├── bid_form.html              # Bid / supplemental bid form
│   ├── my_bid.html                # Bidder's own bid view
│   ├── bids_list.html             # Bid listing (post-opening, admin view)
│   ├── admin_users.html           # Buyer user management (supervisor only)
│   ├── admin_bidders.html         # Bidder management
│   ├── admin_bidders_pending.html # Pending registrations
│   ├── admin_projects.html        # Project management
│   ├── admin_settings.html        # System settings
│   └── error.html                 # Generic error page
│
├── static/
│   └── css/
│       └── style.css              # Global stylesheet (~1,445 lines)
│
├── uploads/                       # File upload directory
│   ├── tender_attachments/        # Tender attachments (public)
│   └── bid_attachments/           # Bid attachments (restricted before opening)
│
└── docs/
    └── 项目文档.md                # Full project documentation (Chinese, 700+ lines)
```

---

## 🗄 数据模型

系统包含 **10 个 SQLAlchemy 模型**，详见 `models.py`：

| 模型 | 表名 | 核心用途 |
|------|------|---------|
| `User` | `users` | 用户账户（supervisor / buyer / bidder），含注册审核状态 |
| `Project` | `projects` | 采购项目分类 |
| `Tender` | `tenders` | 招标公告，含状态机核心字段（开标、中标、答疑等） |
| `TenderAttachment` | `tender_attachments` | 招标附件，无访问限制 |
| `Bid` | `bids` | 投标记录，支持撤回 |
| `BidRevision` | `bid_revisions` | 补充投标修订历史 |
| `BidAttachment` | `bid_attachments` | 投标附件，开标前对其他用户保密 |
| `TenderAllowedBidder` | `tender_allowed_bidders` | 限制性招标投标单位白名单 |
| `TenderLog` | `tender_logs` | 招标编辑历史（时间线审计） |
| `Setting` | `settings` | 系统级键值对配置 |

---

## 🛡 安全体系

| 维度 | 实现 |
|------|------|
| **CSRF 防护** | 基于 Session 的自定义 CSRF Token，每次提交后刷新，拒绝无 Token 或 Token 不匹配的请求 |
| **投标附件保密** | 开标前，投标附件仅对上传者可见；开标后对所有管理员开放（通过 `is_opened` 和 `bidder_id` 双重控制） |
| **密码安全** | Werkzeug `generate_password_hash` 哈希存储；首次登录强制修改默认密码 |
| **文件上传安全** | UUID 重命名存储文件，原始文件名与路径分离，防止路径遍历 |
| **路由权限控制** | 装饰器级 RBAC，未授权 → HTTP 403 |
| **限制性招标** | `TenderAllowedBidder` 白名单机制，未在名单中的投标单位无法提交投标 |
| **投标撤回约束** | 撤回功能仅在开标前可用，开标后锁定 |

---

## 🌐 外部访问

项目内置 `ngrok.exe`，可通过以下命令暴露本地服务至公网：

```bash
ngrok http 8000
```

适用于外网演示或临时远程使用场景。

---

## 📦 依赖清单

```
Flask==3.1.3
Flask-SQLAlchemy==3.1.1
Flask-Login==0.6.3
Werkzeug==3.1.3
```

纯 Python 项目，无 Node.js 或其他运行时依赖。

---

## 🔗 链接

- **GitHub Repository**: [https://github.com/nikaohaas/bidding-system](https://github.com/nikaohaas/bidding-system)
- **完整项目文档**: [项目文档.md](项目文档.md)

---

> © 2025 德盛城招标采购系统。版权所有。