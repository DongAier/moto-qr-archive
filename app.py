"""一车一码带密码锁机车保养档案系统（扫码只读 + 密码解锁管理 + 保真压缩 + 变更留痕）。"""

from datetime import datetime
import hashlib
import hmac
import os
import time

from flask import Flask, abort, flash, redirect, render_template_string, request, session, url_for
from flask_sqlalchemy import SQLAlchemy
from PIL import Image, ImageOps
from sqlalchemy import text
from werkzeug.utils import secure_filename

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def load_local_env(env_path):
    """使用标准库加载同目录 .env 文件，不覆写已存在的系统环境变量。"""
    if not os.path.exists(env_path):
        return
    with open(env_path, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            key = k.strip()
            val = v.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val


load_local_env(os.path.join(BASE_DIR, ".env"))

EDIT_PASSWORD = os.environ.get("EDIT_PASSWORD", "CHANGE_ME_PASSWORD").strip()
URL_SALT = os.environ.get("URL_SALT", "CHANGE_ME_SALT_2026").strip()
APP_SECRET = os.environ.get("APP_SECRET", "dev-secret-change-in-env").strip()
DB_REL_PATH = os.environ.get("DB_PATH", "instance/records_v2.db").strip()
UPLOAD_REL_PATH = os.environ.get("UPLOAD_FOLDER", "static/uploads").strip()
HOST = os.environ.get("HOST", "0.0.0.0").strip()
PORT = int(os.environ.get("PORT", "5000"))

DB_ABS_PATH = DB_REL_PATH if os.path.isabs(DB_REL_PATH) else os.path.join(BASE_DIR, DB_REL_PATH)
UPLOAD_ABS_PATH = UPLOAD_REL_PATH if os.path.isabs(UPLOAD_REL_PATH) else os.path.join(BASE_DIR, UPLOAD_REL_PATH)

os.makedirs(os.path.dirname(DB_ABS_PATH), exist_ok=True)
os.makedirs(UPLOAD_ABS_PATH, exist_ok=True)

app = Flask(__name__)
app.secret_key = APP_SECRET
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{DB_ABS_PATH}"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["UPLOAD_FOLDER"] = UPLOAD_ABS_PATH
db = SQLAlchemy(app)

PRESET_ITEMS = [
    "换机油",
    "换机滤",
    "空滤清洁/更换",
    "火花塞",
    "刹车片/卡钳检查",
    "刹车油更换",
    "链条调整/更换",
    "轮胎检查/更换",
    "前叉油封/减震",
    "防冻液",
    "电瓶检测",
    "气门间隙",
    "全车螺丝紧固",
]


def generate_device_key(device_id: str) -> str:
    """根据设备编号与盐值计算 8 位防猜解校验码（完全兼容旧二维码）。"""
    clean_id = str(device_id).strip()
    mixed = f"{clean_id}-{URL_SALT}"
    return hashlib.md5(mixed.encode("utf-8")).hexdigest()[:8]


def verify_device_key(device_id: str, url_key: str) -> bool:
    expected = generate_device_key(device_id)
    return hmac.compare_digest(str(url_key or "").strip(), expected)


def is_admin_session() -> bool:
    return bool(session.get("is_admin") is True)


def save_compressed_image(file_storage, upload_folder: str, device_id: str, max_side: int = 2048, quality: int = 88):
    """保真轻度压缩上传照片：纠正 EXIF 方向，最长边超 2048px 等比缩放，JPEG q88 保存。"""
    orig_name = secure_filename(file_storage.filename or "")
    if not orig_name:
        return None
    stem = os.path.splitext(orig_name)[0] or "photo"
    ts_ms = int(time.time() * 1000)
    safe_dev = secure_filename(str(device_id)) or "dev"
    out_name = f"{safe_dev}_{ts_ms}_{stem}.jpg"
    out_abs = os.path.join(upload_folder, out_name)

    try:
        file_storage.stream.seek(0)
        img = Image.open(file_storage.stream)
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA", "P"):
            bg = Image.new("RGB", img.size, (255, 255, 255))
            if img.mode == "P":
                img = img.convert("RGBA")
            bg.paste(img, mask=img.split()[-1] if img.mode in ("RGBA", "LA") else None)
            img = bg
        elif img.mode != "RGB":
            img = img.convert("RGB")
        if max(img.size) > max_side:
            img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        img.save(out_abs, format="JPEG", quality=quality, optimize=True)
        return os.path.join(UPLOAD_REL_PATH, out_name).replace("\\", "/")
    except Exception:
        file_storage.stream.seek(0)
        fallback_name = f"{safe_dev}_{ts_ms}_{orig_name}"
        file_storage.save(os.path.join(upload_folder, fallback_name))
        return os.path.join(UPLOAD_REL_PATH, fallback_name).replace("\\", "/")


class VehicleProfile(db.Model):
    __tablename__ = "vehicle_profile"
    id = db.Column(db.Integer, primary_key=True)
    device_id = db.Column(db.String(50), unique=True, nullable=False, index=True)
    model_name = db.Column(db.String(120), default="")
    plate_note = db.Column(db.String(80), default="")
    features = db.Column(db.Text, default="")
    cautions = db.Column(db.Text, default="")
    next_service_date = db.Column(db.String(20), default="")
    next_service_km = db.Column(db.String(30), default="")
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)


class MaintenanceRecord(db.Model):
    __tablename__ = "maintenance_record"
    id = db.Column(db.Integer, primary_key=True)
    device_id = db.Column(db.String(50), nullable=False, index=True)
    content = db.Column(db.Text, nullable=False)
    image_path = db.Column(db.String(200), nullable=True)
    mileage = db.Column(db.String(40), default="")
    items_done = db.Column(db.Text, default="")
    created_at = db.Column(db.DateTime, default=datetime.now)
    updated_at = db.Column(db.DateTime, nullable=True)


def ensure_schema_upgrade():
    """平滑升级旧版 records_v2.db 表结构，100% 保留原有数据。"""
    db.create_all()
    cols = {row[1] for row in db.session.execute(text("PRAGMA table_info(maintenance_record)")).fetchall()}
    alter_cmds = []
    if "mileage" not in cols:
        alter_cmds.append("ALTER TABLE maintenance_record ADD COLUMN mileage VARCHAR(40) DEFAULT ''")
    if "items_done" not in cols:
        alter_cmds.append("ALTER TABLE maintenance_record ADD COLUMN items_done TEXT DEFAULT ''")
    if "updated_at" not in cols:
        alter_cmds.append("ALTER TABLE maintenance_record ADD COLUMN updated_at DATETIME")
    for sql in alter_cmds:
        db.session.execute(text(sql))
    if alter_cmds:
        db.session.commit()


with app.app_context():
    ensure_schema_upgrade()


COMMON_HEAD = """
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<style>
  :root {
    --bg: #f4f6f9;
    --card: #ffffff;
    --border: #e5e7eb;
    --text: #1f2937;
    --muted: #6b7280;
    --blue: #1a73e8;
    --green: #0d904f;
    --red: #d93025;
    --amber: #e37400;
  }
  * { box-sizing: border-box; }
  body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC", sans-serif; background: var(--bg); margin: 0; padding: 14px; color: var(--text); line-height: 1.5; }
  .wrap { max-width: 780px; margin: 0 auto; }
  .card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px; margin-bottom: 14px; box-shadow: 0 2px 6px rgba(0,0,0,0.03); }
  h2, h3 { margin-top: 0; color: #111827; }
  .title-bar { border-left: 4px solid var(--blue); padding-left: 10px; display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; }
  .badge { display: inline-block; padding: 3px 9px; border-radius: 999px; font-size: 12px; font-weight: 600; }
  .b-green { background: #e6f4ea; color: var(--green); }
  .b-blue { background: #e8f0fe; color: var(--blue); }
  .b-red { background: #fce8e6; color: var(--red); }
  .b-amber { background: #fef7e0; color: var(--amber); }
  .b-gray { background: #f3f4f6; color: var(--muted); }
  .grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
  .input, textarea, select { width: 100%; padding: 10px 12px; border: 1px solid #d1d5db; border-radius: 8px; font-size: 14px; outline: none; background: #fff; }
  .input:focus, textarea:focus { border-color: var(--blue); }
  textarea { resize: vertical; min-height: 80px; }
  .btn { display: inline-flex; align-items: center; justify-content: center; gap: 6px; padding: 10px 16px; border-radius: 8px; border: none; font-size: 14px; font-weight: 600; cursor: pointer; text-decoration: none; }
  .btn-blue { background: var(--blue); color: #fff; }
  .btn-green { background: var(--green); color: #fff; }
  .btn-red { background: var(--red); color: #fff; }
  .btn-gray { background: #f3f4f6; color: var(--text); border: 1px solid #d1d5db; }
  .btn-sm { padding: 5px 10px; font-size: 12px; border-radius: 6px; }
  .chips { display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0 12px; }
  .chip-label { display: inline-flex; align-items: center; gap: 4px; padding: 5px 10px; border-radius: 999px; background: #f3f4f6; border: 1px solid #e5e7eb; font-size: 12px; cursor: pointer; user-select: none; }
  .chip-label input { margin: 0; }
  .record-item { border-bottom: 1px solid #eef0f3; padding: 14px 0; }
  .record-item:last-child { border-bottom: none; }
  .record-img { max-width: 100%; border-radius: 8px; margin-top: 10px; max-height: 360px; object-fit: contain; display: block; border: 1px solid var(--border); }
  .flash-msg { background: #e8f0fe; border: 1px solid #b4cef9; color: #174ea6; padding: 10px 12px; border-radius: 8px; margin-bottom: 12px; font-size: 13px; }
  .warn-box { background: #fff8e6; border: 1px solid #f6d58e; border-radius: 8px; padding: 10px 12px; font-size: 13px; margin-top: 8px; }
  @media (max-width: 600px) { .grid-2 { grid-template-columns: 1fr; } }
</style>
"""

HOME_HTML = """<!DOCTYPE html><html><head>""" + COMMON_HEAD + """<title>机车扫码保养档案系统</title></head><body>
<div class="wrap">
  <div class="card">
    <div class="title-bar">
      <h2>🏍️ 一车一码 · 带锁机车保养档案系统</h2>
      <a class="btn btn-blue btn-sm" href="{{ url_for('admin_panel') }}">🔐 店主 / 技师总台</a>
    </div>
    <p style="color:var(--muted);font-size:14px;">请直接扫描车上的专用二维码查看车辆档案与保养记录，或从店主总台登录管理。</p>
    <div style="background:#f9fafb;border:1px solid var(--border);border-radius:10px;padding:12px;font-size:13px;color:#4b5563;">
      <div>• <b>车主 / 外店师傅：</b>扫码免密码即可查看车辆特点、注意事项、下次保养提醒与历次配件更换记录。</div>
      <div style="margin-top:4px;">• <b>授权管理员：</b>输入密码解锁后可建档、登记新保养、核对变更留痕或清空异常档案。</div>
    </div>
  </div>
</div></body></html>"""

ADMIN_HTML = """<!DOCTYPE html><html><head>""" + COMMON_HEAD + """
<title>车行档案管理总台</title>
<script src="https://cdn.jsdelivr.net/npm/qrcodejs@1.0.0/qrcode.min.js" defer></script>
</head><body>
<div class="wrap">
  {% with msgs = get_flashed_messages() %}
    {% for m in msgs %}<div class="flash-msg">{{ m }}</div>{% endfor %}
  {% endwith %}

  {% if not is_admin %}
  <div class="card" style="max-width:440px;margin:40px auto;">
    <h2 class="title-bar">🔐 店主 / 授权技师登录</h2>
    <form method="POST" action="{{ url_for('admin_panel') }}">
      <p><input class="input" type="password" name="password" placeholder="请输入管理密码" required autofocus></p>
      <button class="btn btn-blue" style="width:100%;" type="submit">验证解锁总台</button>
    </form>
  </div>
  {% else %}
  <div class="card">
    <div class="title-bar">
      <h2>🛠️ 车行保养档案总台（共 {{ items|length }} 台车）</h2>
      <form method="POST" action="{{ url_for('logout') }}" style="margin:0;">
        <button class="btn btn-gray btn-sm" type="submit">🔒 锁定退出</button>
      </form>
    </div>

    <div style="background:#f8fafc;border:1px solid var(--border);border-radius:10px;padding:14px;margin:12px 0;">
      <div style="font-weight:700;font-size:14px;margin-bottom:8px;">🏷️ 贴旧码建档 / 生成一车一码贴纸</div>
      <div class="grid-2">
        <input id="new-dev-id" class="input" placeholder="输入设备或贴纸编号（如 MOTO001 / 车牌尾号）">
        <button class="btn btn-blue" type="button" onclick="openOrGenCode()">生成专属码并进入档案</button>
      </div>
      <div id="qr-preview-box" style="display:none;margin-top:12px;padding-top:12px;border-top:1px dashed #d1d5db;">
        <div style="display:flex;gap:14px;align-items:center;flex-wrap:wrap;">
          <div id="qr-canvas" style="background:#fff;padding:8px;border:1px solid #ddd;border-radius:8px;"></div>
          <div style="flex:1;min-width:220px;font-size:13px;">
            <div><b>专属防猜解链接：</b></div>
            <div id="qr-url-text" style="word-break:break-all;color:var(--blue);margin:4px 0 8px;"></div>
            <a id="qr-enter-link" class="btn btn-green btn-sm" href="#">立即打开建档 →</a>
          </div>
        </div>
      </div>
    </div>

    <form method="GET" action="{{ url_for('admin_panel') }}" style="display:flex;gap:8px;">
      <input class="input" name="q" value="{{ q }}" placeholder="搜索编号、车型、车牌备注...">
      <button class="btn btn-gray" type="submit">筛选</button>
    </form>
  </div>

  <div class="card">
    <h3>📋 已建档车辆清单</h3>
    {% if not items %}
      <p style="color:var(--muted);text-align:center;padding:20px 0;">暂无匹配档案</p>
    {% endif %}
    {% for it in items %}
      <div class="record-item" style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;">
        <div>
          <div style="font-weight:700;font-size:15px;">
            {{ it.device_id }}
            {% if it.model_name %}<span style="color:var(--blue);margin-left:6px;">{{ it.model_name }}</span>{% endif %}
            {% if it.plate_note %}<span class="badge b-gray">{{ it.plate_note }}</span>{% endif %}
          </div>
          <div style="font-size:12px;color:var(--muted);margin-top:4px;">
            记录 {{ it.record_count }} 条
            {% if it.next_service_date %} · 下次保养: <b style="color:{{ 'var(--red)' if it.is_due else 'var(--green)' }};">{{ it.next_service_date }}</b>{% endif %}
            {% if it.next_service_km %} ({{ it.next_service_km }}){% endif %}
            {% if it.last_time %} · 最近更新: {{ it.last_time }}{% endif %}
          </div>
        </div>
        <a class="btn btn-blue btn-sm" href="{{ it.url }}">打开档案 →</a>
      </div>
    {% endfor %}
  </div>
  {% endif %}
</div>
<script>
function openOrGenCode() {
  const id = (document.getElementById('new-dev-id').value || '').trim();
  if (!id) return alert('请先输入设备或贴纸编号');
  fetch('/admin/gen_link?device_id=' + encodeURIComponent(id))
    .then(r => r.json())
    .then(res => {
      if (!res.ok) return alert(res.msg || '生成失败');
      const fullUrl = window.location.origin + res.path;
      document.getElementById('qr-preview-box').style.display = 'block';
      document.getElementById('qr-url-text').textContent = fullUrl;
      document.getElementById('qr-enter-link').href = res.path;
      const box = document.getElementById('qr-canvas');
      box.innerHTML = '';
      if (typeof QRCode !== 'undefined') {
        new QRCode(box, { text: fullUrl, width: 128, height: 128 });
      }
    });
}
</script>
</body></html>"""

DEVICE_HTML = """<!DOCTYPE html><html><head>""" + COMMON_HEAD + """
<title>机车保养档案 - {{ device_id }}</title>
<script src="https://cdn.jsdelivr.net/npm/qrcodejs@1.0.0/qrcode.min.js" defer></script>
</head><body>
<div class="wrap">
  {% with msgs = get_flashed_messages() %}
    {% for m in msgs %}<div class="flash-msg">{{ m }}</div>{% endfor %}
  {% endwith %}

  <!-- 车辆概览卡（客户与外店师傅扫码只读可见） -->
  <div class="card">
    <div class="title-bar">
      <h2>🏍️ 档案编号：{{ device_id }}{% if profile and profile.model_name %} · {{ profile.model_name }}{% endif %}</h2>
      <div>
        <span class="badge b-green">🔒 防猜解保护</span>
        {% if is_admin %}
          <span class="badge b-blue">✏️ 已解锁编辑</span>
        {% else %}
          <span class="badge b-gray">👁 只读浏览</span>
        {% endif %}
      </div>
    </div>

    {% if profile %}
      <div style="margin-top:10px;display:flex;flex-wrap:wrap;gap:8px;font-size:13px;">
        {% if profile.plate_note %}<span class="badge b-gray">备注/车牌: {{ profile.plate_note }}</span>{% endif %}
        {% if profile.next_service_date %}
          <span class="badge {{ 'b-red' if is_due else 'b-blue' }}">📅 下次保养日期: {{ profile.next_service_date }}{% if is_due %} (已到期/临近){% endif %}</span>
        {% endif %}
        {% if profile.next_service_km %}
          <span class="badge b-blue">🛣️ 下次保养里程: {{ profile.next_service_km }}</span>
        {% endif %}
      </div>

      {% if profile.features %}
        <div class="warn-box" style="background:#f0f7ff;border-color:#b6d4fe;">
          <b>🔧 车辆特点 / 改装与易损件备注：</b><br>{{ profile.features }}
        </div>
      {% endif %}
      {% if profile.cautions %}
        <div class="warn-box">
          <b>⚠️ 重要注意事项（车主/技师必看）：</b><br>{{ profile.cautions }}
        </div>
      {% endif %}
      {% if profile.updated_at %}
        <div style="font-size:11.5px;color:var(--muted);margin-top:8px;">档案信息更新于：{{ profile.updated_at.strftime('%Y-%m-%d %H:%M') }}</div>
      {% endif %}
    {% else %}
      <p style="color:var(--muted);font-size:13px;margin:8px 0 0;">暂无车辆基础信息（管理员解锁后可补充车型、特点与下次保养提醒）。</p>
    {% endif %}
  </div>

  <!-- 历史保养与变更留痕时间线 -->
  <div class="card">
    <h3>📋 历史维修保养记录 ({{ records|length }} 条)</h3>
    {% if not records %}
      <p style="color:var(--muted);text-align:center;padding:24px 0;">暂无保养记录</p>
    {% endif %}
    {% for r in records %}
      <div class="record-item">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
          <div style="font-size:12.5px;color:var(--muted);">
            📅 <b>{{ r.created_at.strftime('%Y-%m-%d %H:%M') }}</b>
            {% if r.mileage %} · 🛣️ 里程: <b>{{ r.mileage }}</b>{% endif %}
            {% if r.updated_at %} · <span class="badge b-amber">已修改留痕: {{ r.updated_at.strftime('%Y-%m-%d %H:%M') }}</span>{% endif %}
          </div>
          {% if is_admin %}
            <div style="display:flex;gap:6px;">
              <button class="btn btn-gray btn-sm" type="button" onclick="toggleEditBox('edit-box-{{ r.id }}')">编辑</button>
              <form method="POST" action="{{ url_for('delete_record', record_id=r.id) }}" style="margin:0;" onsubmit="return confirm('确定删除这条记录吗？照片将同步清理！')">
                <input type="hidden" name="device_id" value="{{ device_id }}">
                <input type="hidden" name="key" value="{{ dev_key }}">
                <button class="btn btn-red btn-sm" type="submit">删除</button>
              </form>
            </div>
          {% endif %}
        </div>

        {% if r.items_done %}
          <div style="margin:6px 0;display:flex;flex-wrap:wrap;gap:5px;">
            {% for tag in r.items_done.split(',') if tag.strip() %}
              <span class="badge b-blue">✓ {{ tag.strip() }}</span>
            {% endfor %}
          </div>
        {% endif %}

        {% if r.content %}
          <div style="font-size:14px;white-space:pre-wrap;margin-top:6px;">{{ r.content }}</div>
        {% endif %}
        {% if r.image_path %}
          <img class="record-img" src="/{{ r.image_path.lstrip('/') }}" loading="lazy">
        {% endif %}

        {% if is_admin %}
          <form id="edit-box-{{ r.id }}" method="POST" action="{{ url_for('edit_record', record_id=r.id) }}" style="display:none;margin-top:10px;padding:10px;background:#f8fafc;border:1px solid var(--border);border-radius:8px;">
            <input type="hidden" name="device_id" value="{{ device_id }}">
            <input type="hidden" name="key" value="{{ dev_key }}">
            <div class="grid-2" style="margin-bottom:8px;">
              <input class="input" name="mileage" value="{{ r.mileage or '' }}" placeholder="里程（如 12500 km）">
              <input class="input" name="items_done" value="{{ r.items_done or '' }}" placeholder="动过项目（逗号分隔）">
            </div>
            <textarea name="content" placeholder="可选填说明">{{ r.content }}</textarea>
            <div style="margin-top:8px;display:flex;gap:8px;justify-content:flex-end;">
              <button class="btn btn-gray btn-sm" type="button" onclick="toggleEditBox('edit-box-{{ r.id }}')">取消</button>
              <button class="btn btn-blue btn-sm" type="submit">保存修改（将记录变更时间）</button>
            </div>
          </form>
        {% endif %}
      </div>
    {% endfor %}
  </div>

  <!-- 管理员编辑区或解锁栏 -->
  {% if is_admin %}
    <div class="card">
      <h3>📝 完善/更新车辆档案与下次保养提醒</h3>
      <form method="POST" action="{{ url_for('save_profile', device_id=device_id) }}">
        <input type="hidden" name="key" value="{{ dev_key }}">
        <div class="grid-2" style="margin-bottom:8px;">
          <input class="input" name="model_name" value="{{ profile.model_name if profile else '' }}" placeholder="车型名称（如 杜卡迪 V4S / 本田 CB400X）">
          <input class="input" name="plate_note" value="{{ profile.plate_note if profile else '' }}" placeholder="车主简称 / 车牌尾号备注">
          <input class="input" type="date" name="next_service_date" value="{{ profile.next_service_date if profile else '' }}" title="下次保养日期">
          <input class="input" name="next_service_km" value="{{ profile.next_service_km if profile else '' }}" placeholder="下次保养里程（如 15000 km）">
        </div>
        <p><textarea name="features" placeholder="车辆特点（例如：已改直推上泵、全车烧钛螺丝、后牙盘加大等）">{{ profile.features if profile else '' }}</textarea></p>
        <p><textarea name="cautions" placeholder="重要注意事项（例如：前叉有轻微渗油需复查、放油螺丝建议只打20Nm）">{{ profile.cautions if profile else '' }}</textarea></p>
        <button class="btn btn-blue" type="submit">保存车辆基础档案</button>
      </form>
    </div>

    <div class="card">
      <h3 style="color:var(--green);">✍️ 登记本次保养/维修记录</h3>
      <form method="POST" action="{{ url_for('add_record', device_id=device_id) }}" enctype="multipart/form-data">
        <input type="hidden" name="key" value="{{ dev_key }}">
        <input class="input" name="mileage" placeholder="当前表显里程（如 12,300 km）" style="margin-bottom:8px;">
        <div style="font-size:12.5px;color:var(--muted);">快捷勾选本次动过的项目：</div>
        <div class="chips">
          {% for item in preset_items %}
            <label class="chip-label"><input type="checkbox" name="items_done" value="{{ item }}"> {{ item }}</label>
          {% endfor %}
        </div>
        <textarea name="content" placeholder="可选填：详细说明动了什么、换了什么配件（也可直接只传照片或勾选上方项目）..."></textarea>
        <div style="margin:10px 0 12px;font-size:13px;">
          <label><b>📸 现场拍照上传（自动高画质轻压缩）：</b></label><br>
          <input type="file" name="photo" accept="image/*" style="margin-top:6px;">
        </div>
        <button class="btn btn-green" style="width:100%;" type="submit">提交本次保养记录</button>
      </form>
    </div>

    <div class="card">
      <h3>📤 分享与二维码（区分两种用途）</h3>
      <div class="grid-2">
        <div style="background:#f8fafc;border:1px solid var(--border);border-radius:10px;padding:12px;">
          <div style="font-weight:700;font-size:13px;margin-bottom:6px;">🏷️ 用途 1：传输本车笔记（贴车二维码）</div>
          <div style="font-size:12px;color:var(--muted);margin-bottom:10px;">
            客户或外店修车师傅扫此码，直接只读查看本车图文档案；后续你每次更新保养，贴纸二维码永久有效无需重换。
          </div>
          <div style="display:flex;gap:12px;align-items:center;flex-wrap:wrap;">
            <div id="device-qr-box" style="background:#fff;padding:6px;border:1px solid #ddd;border-radius:8px;"></div>
            <div style="flex:1;min-width:140px;font-size:11.5px;">
              <div id="device-share-url" style="word-break:break-all;color:var(--blue);margin-bottom:6px;"></div>
              <button class="btn btn-blue btn-sm" type="button" onclick="copyDeviceShareUrl()">📋 复制本车档案链接</button>
            </div>
          </div>
        </div>
        <div style="background:#f8fafc;border:1px solid var(--border);border-radius:10px;padding:12px;">
          <div style="font-weight:700;font-size:13px;margin-bottom:6px;">🚀 用途 2：让同行建立自己的仓库</div>
          <div style="font-size:12px;color:var(--muted);margin-bottom:10px;">
            如果其他修车师傅也想要同款工具，把开源仓库发给他一键 Fork 自建或使用免注册静态版，<b>绝对不会带出你的客户资料</b>。
          </div>
          <div style="font-size:12px;word-break:break-all;color:var(--blue);margin-bottom:8px;">https://github.com/DongAier/moto-qr-archive</div>
          <a class="btn btn-gray btn-sm" href="https://github.com/DongAier/moto-qr-archive" target="_blank">打开 GitHub 开源仓库 →</a>
        </div>
      </div>
    </div>

    <div class="card" style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;">
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <a class="btn btn-gray btn-sm" href="{{ url_for('admin_panel') }}">← 返回车行总台</a>
        <form method="POST" action="{{ url_for('logout') }}" style="margin:0;">
          <input type="hidden" name="next_url" value="{{ url_for('view_device', device_id=device_id, key=dev_key) }}">
          <button class="btn btn-blue btn-sm" type="submit">🔒 锁定退出（切回只读）</button>
        </form>
      </div>
      <form method="POST" action="{{ url_for('clear_device', device_id=device_id) }}" style="margin:0;" onsubmit="return confirm('高危操作：确定清空该车全部档案与照片吗？不可恢复！')">
        <input type="hidden" name="key" value="{{ dev_key }}">
        <button class="btn btn-red btn-sm" type="submit">🗑️ 清空整车档案</button>
      </form>
    </div>
  {% else %}
    <div class="card" style="background:#fffdf5;border:1px dashed #eab308;">
      <div style="font-size:13px;color:#854d0e;margin-bottom:8px;">🔐 <b>维修技师 / 店主专用：</b>输入授权密码后即可登记新记录、更新下次保养或核对修改档案</div>
      <form method="POST" action="{{ url_for('unlock_device', device_id=device_id) }}" style="display:flex;gap:8px;">
        <input type="hidden" name="key" value="{{ dev_key }}">
        <input class="input" type="password" name="password" placeholder="请输入管理密码" required>
        <button class="btn btn-blue" style="white-space:nowrap;" type="submit">解锁编辑</button>
      </form>
    </div>
  {% endif %}
</div>
<script>
function toggleEditBox(id) {
  const el = document.getElementById(id);
  el.style.display = (el.style.display === 'none' || !el.style.display) ? 'block' : 'none';
}
function copyDeviceShareUrl() {
  const url = window.location.href.split('#')[0];
  navigator.clipboard.writeText(url).then(
    () => alert('本车只读档案链接已复制！不含管理密码'),
    () => alert('请手动复制地址栏链接')
  );
}
window.addEventListener('DOMContentLoaded', () => {
  const qrBox = document.getElementById('device-qr-box');
  const urlEl = document.getElementById('device-share-url');
  if (qrBox && urlEl) {
    const cleanUrl = window.location.href.split('#')[0];
    urlEl.textContent = cleanUrl;
    if (typeof QRCode !== 'undefined') {
      new QRCode(qrBox, { text: cleanUrl, width: 120, height: 120 });
    }
  }
});
</script>
</body></html>"""


@app.route("/", methods=["GET"])
def home():
    return render_template_string(HOME_HTML)


@app.route("/admin", methods=["GET", "POST"])
def admin_panel():
    if request.method == "POST":
        pwd = request.form.get("password", "").strip()
        if hmac.compare_digest(pwd, EDIT_PASSWORD):
            session["is_admin"] = True
            return redirect(url_for("admin_panel"))
        flash("密码错误，请重试")
        return redirect(url_for("admin_panel"))

    admin_ok = is_admin_session()
    if not admin_ok:
        return render_template_string(ADMIN_HTML, is_admin=False, items=[], q="")

    q = request.args.get("q", "").strip().lower()
    profiles = {p.device_id: p for p in VehicleProfile.query.all()}
    rec_rows = MaintenanceRecord.query.order_by(MaintenanceRecord.created_at.desc()).all()

    grouped = {}
    for dev_id, prof in profiles.items():
        grouped[dev_id] = {"profile": prof, "count": 0, "last_time": prof.updated_at}
    for r in rec_rows:
        g = grouped.setdefault(r.device_id, {"profile": None, "count": 0, "last_time": None})
        g["count"] += 1
        if r.created_at and (not g["last_time"] or r.created_at > g["last_time"]):
            g["last_time"] = r.created_at

    today_str = datetime.now().strftime("%Y-%m-%d")
    items = []
    for dev_id, info in grouped.items():
        prof = info["profile"]
        model_name = prof.model_name if prof else ""
        plate_note = prof.plate_note if prof else ""
        if q and q not in f"{dev_id} {model_name} {plate_note}".lower():
            continue
        next_date = prof.next_service_date if prof else ""
        items.append({
            "device_id": dev_id,
            "model_name": model_name,
            "plate_note": plate_note,
            "record_count": info["count"],
            "next_service_date": next_date,
            "next_service_km": prof.next_service_km if prof else "",
            "is_due": bool(next_date and next_date <= today_str),
            "last_time": info["last_time"].strftime("%Y-%m-%d %H:%M") if info["last_time"] else "",
            "url": url_for("view_device", device_id=dev_id, key=generate_device_key(dev_id)),
        })
    items.sort(key=lambda x: x["last_time"], reverse=True)
    return render_template_string(ADMIN_HTML, is_admin=True, items=items, q=request.args.get("q", ""))


@app.route("/admin/gen_link", methods=["GET"])
def admin_gen_link():
    if not is_admin_session():
        return {"ok": False, "msg": "未登录管理总台"}, 403
    dev_id = (request.args.get("device_id") or "").strip()
    if not dev_id:
        return {"ok": False, "msg": "编号不能为空"}, 400
    path = url_for("view_device", device_id=dev_id, key=generate_device_key(dev_id))
    return {"ok": True, "device_id": dev_id, "path": path}


@app.route("/logout", methods=["POST"])
def logout():
    session.pop("is_admin", None)
    next_url = request.form.get("next_url", "")
    if next_url.startswith("/"):
        return redirect(next_url)
    return redirect(url_for("home"))


@app.route("/device/<device_id>", methods=["GET"])
def view_device(device_id):
    url_key = request.args.get("key", "")
    if not verify_device_key(device_id, url_key):
        abort(403)

    profile = VehicleProfile.query.filter_by(device_id=device_id).first()
    records = MaintenanceRecord.query.filter_by(device_id=device_id).order_by(MaintenanceRecord.created_at.desc()).all()
    today_str = datetime.now().strftime("%Y-%m-%d")
    is_due = bool(profile and profile.next_service_date and profile.next_service_date <= today_str)

    return render_template_string(
        DEVICE_HTML,
        device_id=device_id,
        dev_key=url_key,
        profile=profile,
        records=records,
        is_admin=is_admin_session(),
        is_due=is_due,
        preset_items=PRESET_ITEMS,
    )


@app.route("/device/<device_id>/unlock", methods=["POST"])
def unlock_device(device_id):
    url_key = request.form.get("key", "")
    if not verify_device_key(device_id, url_key):
        abort(403)
    pwd = request.form.get("password", "").strip()
    if hmac.compare_digest(pwd, EDIT_PASSWORD):
        session["is_admin"] = True
        flash("已解锁管理员编辑权限")
    else:
        flash("密码错误，保持只读模式")
    return redirect(url_for("view_device", device_id=device_id, key=url_key))


@app.route("/device/<device_id>/profile", methods=["POST"])
def save_profile(device_id):
    url_key = request.form.get("key", "")
    if not verify_device_key(device_id, url_key) or not is_admin_session():
        abort(403)
    profile = VehicleProfile.query.filter_by(device_id=device_id).first()
    if not profile:
        profile = VehicleProfile(device_id=device_id)
        db.session.add(profile)
    profile.model_name = request.form.get("model_name", "").strip()
    profile.plate_note = request.form.get("plate_note", "").strip()
    profile.features = request.form.get("features", "").strip()
    profile.cautions = request.form.get("cautions", "").strip()
    profile.next_service_date = request.form.get("next_service_date", "").strip()
    profile.next_service_km = request.form.get("next_service_km", "").strip()
    profile.updated_at = datetime.now()
    db.session.commit()
    flash("车辆基础档案已保存")
    return redirect(url_for("view_device", device_id=device_id, key=url_key))


@app.route("/device/<device_id>/add", methods=["POST"])
def add_record(device_id):
    url_key = request.form.get("key", "")
    if not verify_device_key(device_id, url_key) or not is_admin_session():
        abort(403)

    content = request.form.get("content", "").strip()
    mileage = request.form.get("mileage", "").strip()
    checked_items = [x.strip() for x in request.form.getlist("items_done") if x.strip()]
    items_str = ", ".join(checked_items)

    file = request.files.get("photo")
    image_rel = save_compressed_image(file, app.config["UPLOAD_FOLDER"], device_id) if (file and file.filename) else None

    if not content and not items_str and not image_rel:
        flash("请至少填写说明、勾选项目或上传一张照片")
        return redirect(url_for("view_device", device_id=device_id, key=url_key))

    new_rec = MaintenanceRecord(
        device_id=device_id,
        content=content,
        image_path=image_rel,
        mileage=mileage,
        items_done=items_str,
    )
    db.session.add(new_rec)
    db.session.commit()
    flash("新保养记录已登记")
    return redirect(url_for("view_device", device_id=device_id, key=url_key))


@app.route("/device/edit/<int:record_id>", methods=["POST"])
def edit_record(record_id):
    device_id = request.form.get("device_id", "")
    url_key = request.form.get("key", "")
    if not verify_device_key(device_id, url_key) or not is_admin_session():
        abort(403)

    rec = MaintenanceRecord.query.filter_by(id=record_id, device_id=device_id).first_or_404()
    rec.content = request.form.get("content", "").strip()
    rec.mileage = request.form.get("mileage", "").strip()
    rec.items_done = request.form.get("items_done", "").strip()
    rec.updated_at = datetime.now()
    db.session.commit()
    flash("记录已更新并保留修改时间留痕")
    return redirect(url_for("view_device", device_id=device_id, key=url_key))


@app.route("/device/delete/<int:record_id>", methods=["POST"])
def delete_record(record_id):
    device_id = request.form.get("device_id", "")
    url_key = request.form.get("key", "")
    if not verify_device_key(device_id, url_key) or not is_admin_session():
        abort(403)

    rec = MaintenanceRecord.query.filter_by(id=record_id, device_id=device_id).first()
    if rec:
        if rec.image_path:
            abs_img = rec.image_path if os.path.isabs(rec.image_path) else os.path.join(BASE_DIR, rec.image_path)
            if os.path.exists(abs_img):
                try:
                    os.remove(abs_img)
                except OSError:
                    pass
        db.session.delete(rec)
        db.session.commit()
        flash("已删除该条记录")
    return redirect(url_for("view_device", device_id=device_id, key=url_key))


@app.route("/device/<device_id>/clear", methods=["POST"])
def clear_device(device_id):
    url_key = request.form.get("key", "")
    if not verify_device_key(device_id, url_key) or not is_admin_session():
        abort(403)

    recs = MaintenanceRecord.query.filter_by(device_id=device_id).all()
    for rec in recs:
        if rec.image_path:
            abs_img = rec.image_path if os.path.isabs(rec.image_path) else os.path.join(BASE_DIR, rec.image_path)
            if os.path.exists(abs_img):
                try:
                    os.remove(abs_img)
                except OSError:
                    pass
        db.session.delete(rec)
    VehicleProfile.query.filter_by(device_id=device_id).delete()
    db.session.commit()
    flash(f"已彻底清空设备 {device_id} 的全部档案与图片")
    return redirect(url_for("admin_panel"))


if __name__ == "__main__":
    app.run(host=HOST, port=PORT)
