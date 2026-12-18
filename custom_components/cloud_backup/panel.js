/* 云备份侧边栏面板（原生 Web Component，无第三方依赖）
 * HA 通过 extra module 加载本文件后，侧边栏面板渲染 <cloud_backup-panel>，
 * 组件从 hass 属性获取 fetchWithAuth 进行接口调用（HA 标准鉴权）。
 *
 * 说明：panel_custom 用 module_url 注册且 embed_iframe=False（默认）时，HA 会直接
 * document.createElement("cloud_backup-panel") 挂到主窗口的 <ha-panel-custom> 里，
 * 不走 iframe，因此组件的 CSS 变量、事件冒泡都与 HA 主界面同域。
 * 但 HA 的 app-header 是各内建面板自己渲染的，自定义面板拿不到，所以这里自绘一条
 * 同规格顶栏，并把菜单按钮的点击通过 hass-toggle-menu 事件交回 HA。
 */
const API = "/api/cloud_backup";

function esc(s) {
  const d = document.createElement("div");
  d.textContent = s === undefined || s === null ? "" : String(s);
  return d.innerHTML;
}

function escAttr(s) {
  return esc(s).replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

function fmtSize(n) {
  if (n === undefined || n === null) return "-";
  if (n < 1024) return n + " B";
  if (n < 1048576) return (n / 1024).toFixed(1) + " KB";
  if (n < 1073741824) return (n / 1048576).toFixed(1) + " MB";
  return (n / 1073741824).toFixed(2) + " GB";
}

function fmtDate(s) {
  return (s || "").replace("T", " ").split(".")[0];
}

const ICONS = {
  menu: "M3,6H21V8H3V6M3,11H21V13H3V11M3,16H21V18H3V16Z",
  refresh:
    "M17.65,6.35C16.2,4.9 14.21,4 12,4A8,8 0 0,0 4,12A8,8 0 0,0 12,20C15.73,20 18.84,17.45 19.73,14H17.65C16.83,16.33 14.61,18 12,18A6,6 0 0,1 6,12A6,6 0 0,1 12,6C13.66,6 15.14,6.69 16.22,7.78L13,11H20V4L17.65,6.35Z",
  broom:
    "M19.36,2.72L20.78,4.14L15.65,9.27C16.35,12.16 15.57,15.5 13.55,17.95L6.05,10.45C8.5,8.43 11.84,7.65 14.73,8.35L19.36,2.72M3,21V19H9.5L11.5,17L12.5,18L10.5,20H21V21H3Z",
  restore:
    "M12,3C7.03,3 3,7.03 3,12C3,16.97 7.03,21 12,21C16.97,21 21,16.97 21,12C21,7.03 16.97,3 12,3M12,19C8.13,19 5,15.87 5,12C5,8.13 8.13,5 12,5C15.87,5 19,8.13 19,12C19,15.87 15.87,19 12,19M15,12L11,16V13H8V11H11V8L15,12Z",
  trash:
    "M9,3V4H4V6H5V19A2,2 0 0,0 7,21H17A2,2 0 0,0 19,19V6H20V4H15V3H9M7,6H17V19H7V6M9,8V17H11V8H9M13,8V17H15V8H13Z",
  close: "M19,6.41L17.59,5L12,10.59L6.41,5L5,6.41L10.59,12L5,17.59L6.41,19L12,13.41L17.59,19L19,17.59L13.41,12L19,6.41Z",
  cloud:
    "M19.35,10.04C18.67,6.59 15.64,4 12,4C9.11,4 6.6,5.64 5.35,8.04C2.34,8.36 0,10.91 0,14A6,6 0 0,0 6,20H19A5,5 0 0,0 24,15C24,12.65 22.36,10.64 20.21,10.11L19.35,10.04Z",
  folder:
    "M20,18H4V8H20M20,6H12L10,4H4C2.89,4 2,4.89 2,6V18A2,2 0 0,0 4,20H20A2,2 0 0,0 22,18V8C22,6.89 21.1,6 20,6Z",
};

function icon(name, size) {
  const s = size || 24;
  return `<svg viewBox="0 0 24 24" width="${s}" height="${s}" aria-hidden="true"><path d="${ICONS[name]}"></path></svg>`;
}

const STYLES = `
:host {
  --cb-surface: var(--card-background-color, #ffffff);
  --cb-bg: var(--primary-background-color, #fafafa);
  display: block;
  min-height: calc(100vh - var(--safe-area-inset-top, 0px) - var(--safe-area-inset-bottom, 0px));
  background: var(--cb-bg);
  color: var(--primary-text-color, #212121);
  font-family: var(--ha-font-family-body, var(--paper-font-body1_-_font-family, "Roboto", "Noto", system-ui, -apple-system, sans-serif));
  -webkit-font-smoothing: antialiased;
}

/* ---------- HA 同款应用头 ---------- */
.app-header {
  position: sticky;
  top: 0;
  z-index: 10;
  display: flex;
  align-items: center;
  gap: 4px;
  height: 56px;
  padding: 0 8px;
  box-sizing: border-box;
  background: var(--app-header-background-color, var(--primary-background-color, #fafafa));
  color: var(--app-header-text-color, var(--primary-text-color, #212121));
  box-shadow: var(--app-header-box-shadow, 0 2px 4px rgba(0, 0, 0, 0.08));
}
.app-header .title {
  flex: 1;
  min-width: 0;
  margin: 0 8px;
  font-size: 20px;
  font-weight: 400;
  line-height: 1.2;
  letter-spacing: 0;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.icon-btn {
  display: inline-grid;
  place-items: center;
  width: 40px;
  height: 40px;
  flex: 0 0 auto;
  padding: 0;
  border: none;
  border-radius: 50%;
  background: transparent;
  color: inherit;
  cursor: pointer;
  transition: background-color 0.15s ease;
}
.icon-btn svg { fill: currentColor; opacity: 0.85; }
.icon-btn:hover { background: var(--secondary-background-color, rgba(0, 0, 0, 0.06)); }
.icon-btn:hover svg { opacity: 1; }
.icon-btn:focus-visible { outline: 2px solid var(--primary-color, #03a9f4); outline-offset: -2px; }
.icon-btn.rotating svg { animation: cb-spin 0.9s linear infinite; }
@keyframes cb-spin { to { transform: rotate(360deg); } }

/* ---------- 内容区 ---------- */
.content {
  max-width: 1120px;
  margin: 0 auto;
  padding: 16px 16px 40px;
  box-sizing: border-box;
}
.instance {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin: 0 2px 16px;
  font-size: 13px;
  color: var(--secondary-text-color, #727272);
}
.instance svg { fill: currentColor; opacity: 0.7; }
.instance code {
  padding: 2px 6px;
  border-radius: 4px;
  background: var(--secondary-background-color, rgba(0, 0, 0, 0.05));
  font-family: var(--ha-font-family-code, ui-monospace, SFMono-Regular, Consolas, monospace);
  font-size: 12px;
  color: var(--primary-text-color, #212121);
  word-break: break-all;
}
.instance .dot { opacity: 0.5; }

/* ---------- 提示条 ---------- */
.msg {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  margin-bottom: 16px;
  padding: 12px 14px;
  border-radius: 8px;
  font-size: 14px;
  line-height: 1.5;
  background: var(--secondary-background-color, rgba(0, 0, 0, 0.04));
  border-left: 3px solid var(--success-color, #43a047);
}
.msg.err { border-left-color: var(--error-color, #db4437); color: var(--error-color, #db4437); }

/* ---------- 备份卡片列表 ---------- */
.card {
  background: var(--cb-surface);
  border-radius: var(--ha-card-border-radius, 12px);
  box-shadow: var(--ha-card-box-shadow, 0 1px 3px rgba(0, 0, 0, 0.08));
  border: var(--ha-card-border-width, 1px) solid var(--ha-card-border-color, transparent);
  overflow: hidden;
}
.row {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 16px;
  min-height: 64px;
  box-sizing: border-box;
  border-top: 1px solid var(--divider-color, rgba(0, 0, 0, 0.12));
  transition: background-color 0.12s ease;
}
.row:first-child { border-top: none; }
.row:hover { background: var(--secondary-background-color, rgba(0, 0, 0, 0.03)); }
.row .main { flex: 1; min-width: 0; }
.row .name {
  font-size: 15px;
  font-weight: 500;
  line-height: 1.35;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.row .meta {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-top: 4px;
  font-size: 12.5px;
  color: var(--secondary-text-color, #727272);
}
.row .meta .sep { opacity: 0.45; }
.row .badge {
  padding: 1px 8px;
  border-radius: 999px;
  font-size: 11.5px;
  line-height: 1.6;
  background: rgba(255, 152, 0, 0.16);
  color: var(--warning-color, #ff9800);
}
.row .ops {
  display: flex;
  align-items: center;
  gap: 2px;
  flex: 0 0 auto;
}

/* ---------- 按钮 ---------- */
.btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 36px;
  padding: 0 12px;
  border: none;
  border-radius: 18px;
  background: transparent;
  color: var(--primary-color, #03a9f4);
  font: inherit;
  font-size: 14px;
  font-weight: 500;
  cursor: pointer;
  transition: background-color 0.15s ease;
}
.btn svg { fill: currentColor; }
.btn:hover { background: var(--secondary-background-color, rgba(0, 0, 0, 0.06)); }
.btn:focus-visible { outline: 2px solid var(--primary-color, #03a9f4); outline-offset: -2px; }
.btn.danger { color: var(--error-color, #db4437); }
.btn.neutral { color: var(--primary-text-color, #212121); }
.btn.icon-only { width: 40px; padding: 0; justify-content: center; border-radius: 50%; }
.btn[disabled] { opacity: 0.4; pointer-events: none; }

/* ---------- 空状态 ---------- */
.empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  padding: 64px 20px;
  color: var(--secondary-text-color, #727272);
  font-size: 14px;
  text-align: center;
}
.empty svg { fill: currentColor; opacity: 0.35; }
.empty .empty-title { font-size: 16px; color: var(--primary-text-color, #212121); opacity: 0.8; }

/* ---------- 加载骨架 ---------- */
.skeleton { padding: 12px 16px; }
.skeleton i {
  display: block;
  height: 14px;
  border-radius: 7px;
  background: var(--secondary-background-color, rgba(0, 0, 0, 0.06));
  animation: cb-pulse 1.2s ease-in-out infinite;
}
.skeleton i + i { margin-top: 10px; width: 40%; }
@keyframes cb-pulse { 50% { opacity: 0.4; } }

/* ---------- 弹窗（HA dialog 风格） ---------- */
.modal {
  position: fixed;
  inset: 0;
  z-index: 999;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px;
  box-sizing: border-box;
  background: rgba(0, 0, 0, 0.5);
}
.dialog {
  display: flex;
  flex-direction: column;
  width: min(760px, 100%);
  max-height: calc(100vh - 32px);
  box-sizing: border-box;
  border-radius: var(--ha-card-border-radius, 12px);
  background: var(--cb-surface);
  color: var(--primary-text-color, #212121);
  box-shadow: 0 12px 40px rgba(0, 0, 0, 0.28);
  overflow: hidden;
}
.dialog-head {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 18px 20px 6px 24px;
}
.dialog-head .dialog-title {
  flex: 1;
  min-width: 0;
  font-size: 22px;
  font-weight: 400;
  line-height: 1.3;
}
.dialog-body { padding: 4px 24px 8px; overflow: auto; flex: 1; min-height: 0; }
.dialog-foot {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 12px 16px 16px;
  justify-content: flex-end;
}
.status {
  font-size: 13.5px;
  color: var(--secondary-text-color, #727272);
  word-break: break-all;
  margin: 8px 0 10px;
}
.bar {
  height: 4px;
  border-radius: 2px;
  background: var(--divider-color, rgba(0, 0, 0, 0.12));
  overflow: hidden;
}
.bar > div { height: 100%; width: 0; background: var(--primary-color, #03a9f4); transition: width 0.3s ease; }
.note { font-size: 14px; line-height: 1.7; margin: 10px 0 8px; word-break: break-word; }
.note.err { color: var(--error-color, #db4437); }
.hint { font-size: 12.5px; line-height: 1.6; color: var(--secondary-text-color, #727272); margin-top: 10px; }

/* ---------- 文件树 ---------- */
#treeBox {
  overflow: auto;
  max-height: calc(100vh - 320px);
  min-height: 200px;
  padding: 8px 12px;
  border-radius: 8px;
  background: var(--secondary-background-color, rgba(0, 0, 0, 0.04));
  font-size: 13.5px;
  box-sizing: border-box;
}
#treeBox summary {
  display: grid;
  grid-template-columns: 16px 16px 1fr;
  align-items: center;
  gap: 6px;
  padding: 3px 0;
  cursor: pointer;
  list-style: none;
  color: var(--primary-text-color, #212121);
}
#treeBox summary::-webkit-details-marker { display: none; }
#treeBox summary svg { fill: currentColor; opacity: 0.6; }
.file-row {
  display: grid;
  grid-template-columns: 16px 16px 1fr auto;
  align-items: center;
  gap: 6px;
  padding: 3px 0;
  border-radius: 4px;
  cursor: pointer;
}
.file-row:hover { background: var(--cb-surface); }
.file-row .fname { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.file-row .fsize { color: var(--secondary-text-color, #9e9e9e); font-size: 12px; }
input[type="checkbox"] { width: 16px; height: 16px; margin: 0; accent-color: var(--primary-color, #03a9f4); }

/* ---------- 输入框 ---------- */
.field {
  flex: 1;
  min-width: 180px;
  height: 40px;
  padding: 0 12px;
  box-sizing: border-box;
  border: none;
  border-radius: 8px;
  background: var(--secondary-background-color, rgba(0, 0, 0, 0.05));
  color: var(--primary-text-color, #212121);
  font: inherit;
  font-size: 14px;
  outline: none;
}
.field:focus { box-shadow: 0 0 0 2px var(--primary-color, #03a9f4); }
.field-label { font-size: 13px; color: var(--secondary-text-color, #727272); }

@media (max-width: 640px) {
  .content { padding: 12px 12px 32px; }
  .row { flex-wrap: wrap; gap: 8px; padding: 12px; }
  .row .ops { width: 100%; justify-content: flex-end; }
  .dialog-head { padding: 16px 12px 4px 20px; }
  .dialog-body { padding: 4px 16px 8px; }
  .dialog-foot { padding: 8px 12px 12px; }
  .btn { height: 34px; padding: 0 10px; }
}
`;

class CloudBackupPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._hass = null;
    this._backups = null;
    this._info = null;
    this._loading = false;
    this._msg = null;
    this._modal = null;
    this._pollTimer = null;

    this.shadowRoot.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-action]");
      if (btn) this.handleAction(btn.dataset);
    });
    this.shadowRoot.addEventListener("change", (e) => this.handleChange(e));
    // 文件夹行的复选框在 <summary> 里：只阻止这次 click 冒泡到 summary，
    // 避免顺带折叠目录；不要 preventDefault/手动取反——浏览器的勾选在
    // click 派发前就已经切换好了，勾选逻辑统一由随后的 change 事件处理。
    this.shadowRoot.addEventListener(
      "click",
      (e) => {
        const t = e.target;
        if (t instanceof HTMLInputElement && t.dataset.dir !== undefined) {
          e.stopPropagation();
        }
      },
      true
    );
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    // 只在首次拿到 hass 时拉数据；后续 hass 状态推送不再整页重绘，
    // 否则会打断弹窗里的勾选、滚动和输入。
    if (first) {
      this.loadInfo();
      this.loadList();
    }
  }

  disconnectedCallback() {
    clearInterval(this._pollTimer);
  }

  async api(path, opts) {
    opts = Object.assign({ headers: { "Content-Type": "application/json" } }, opts || {});
    let data = {};
    try {
      const res = await this._hass.fetchWithAuth(API + path, opts);
      data = await res.json();
    } catch (err) {
      return { error: "请求失败：" + err };
    }
    return data || {};
  }

  // ---------- 主界面 ----------

  async loadInfo() {
    const data = await this.api("/info");
    if (!data.error) this._info = data;
    this.render();
  }

  async loadList() {
    this._loading = true;
    this.render();
    const data = await this.api("/list");
    this._loading = false;
    if (data.error) {
      this._msg = { text: "获取备份列表失败：" + data.error, isErr: true };
      this._backups = [];
    } else {
      this._backups = data.backups || [];
    }
    this.render();
  }

  render() {
    this.shadowRoot.innerHTML = `<style>${STYLES}</style>${this.renderMain()}<div id="modalBox">${this.renderModalHtml()}</div>`;
  }

  renderHeader() {
    return `<header class="app-header">
      <button class="icon-btn" data-action="toggle-menu" title="打开侧边栏" aria-label="打开侧边栏">${icon("menu")}</button>
      <div class="title">云备份</div>
      <button class="icon-btn${this._loading ? " rotating" : ""}" data-action="refresh" title="刷新列表" aria-label="刷新列表">${icon("refresh")}</button>
      <button class="icon-btn" data-action="cleanup" title="清理临时文件" aria-label="清理临时文件">${icon("broom")}</button>
    </header>`;
  }

  /** 配置目录由后端按 hass.config.config_dir 下发，前端不写死路径。 */
  _configDir() {
    return (this._info && this._info.config_dir) || "HA 配置目录";
  }

  renderInstance() {
    if (!this._info || !this._info.prefix) return "";
    const total = (this._backups || []).reduce((s, b) => s + (b.size || 0), 0);
    const count = this._backups ? `${this._backups.length} 份备份` : "";
    const size = this._backups && this._backups.length ? ` · 共 ${fmtSize(total)}` : "";
    const uuid = (this._info.instance_uuid || "").slice(0, 8);
    return `<div class="instance">
      ${icon("cloud", 18)}
      <span>本实例目录</span>
      <code>${esc(this._info.prefix)}</code>
      <span class="dot">·</span>
      <span>UUID ${esc(uuid)}</span>
      ${count ? `<span class="dot">·</span><span>${esc(count + size)}</span>` : ""}
    </div>`;
  }

  renderRows() {
    if (this._loading && !this._backups) {
      return `<div class="skeleton"><i></i><i></i><i></i></div>`;
    }
    if (!this._backups || !this._backups.length) {
      return `<div class="empty">
        ${icon("cloud", 56)}
        <div class="empty-title">云端暂无备份</div>
        <div>在 HA「设置 → 系统 → 备份」里点「立即备份」即可上传到本实例目录</div>
      </div>`;
    }
    return this._backups
      .map((b) => {
        const parts = [
          `<span>${esc(fmtDate(b.date))}</span>`,
          `<span>${fmtSize(b.size)}</span>`,
          b.homeassistant_version ? `<span>HA ${esc(b.homeassistant_version)}</span>` : "",
          b.protected ? '<span class="badge">加密</span>' : "",
        ].filter(Boolean);
        return `<div class="row">
          <div class="main">
            <div class="name" title="${escAttr(b.filename || b.name)}">${esc(b.filename || b.name)}</div>
            <div class="meta">${parts.join('<span class="sep">·</span>')}</div>
          </div>
          <div class="ops">
            <button class="btn" data-action="restore" data-id="${escAttr(b.backup_id)}" title="选择部分文件还原">${icon("folder", 18)}选择还原</button>
            <button class="btn icon-only" data-action="restore-full" data-id="${escAttr(b.backup_id)}" data-protected="${b.protected}" title="整包还原" aria-label="整包还原">${icon("restore", 22)}</button>
            <button class="btn icon-only danger" data-action="delete" data-id="${escAttr(b.backup_id)}" title="删除" aria-label="删除">${icon("trash", 22)}</button>
          </div>
        </div>`;
      })
      .join("");
  }

  renderMain() {
    const msg = this._msg
      ? `<div class="msg ${this._msg.isErr ? "err" : ""}">${esc(this._msg.text)}</div>`
      : "";
    return `${this.renderHeader()}
      <div class="content">
        ${this.renderInstance()}
        ${msg}
        <div class="card">${this.renderRows()}</div>
      </div>`;
  }

  // ---------- 事件 ----------

  handleAction(ds) {
    switch (ds.action) {
      case "toggle-menu":
        this.dispatchEvent(
          new CustomEvent("hass-toggle-menu", { bubbles: true, composed: true, detail: { open: true } })
        );
        break;
      case "refresh": this.loadInfo(); this.loadList(); break;
      case "cleanup": this.cleanup(); break;
      case "restore": this.selectRestore(ds.id); break;
      case "restore-full": this.fullRestore(ds.id, ds.protected === "true"); break;
      case "delete": this.deleteBackup(ds.id); break;
      case "close-modal": this.closeModal(); break;
      case "do-restore": this.startRestore(); break;
    }
  }

  handleChange(e) {
    const t = e.target;
    if (!this._modal || !this._modal.checked) return;
    if (t.dataset.dir !== undefined) {
      const prefix = t.dataset.dir + "/";
      this.shadowRoot.querySelectorAll("input[data-file]").forEach((cb) => {
        if (cb.dataset.path.indexOf(prefix) === 0) {
          cb.checked = t.checked;
          if (t.checked) this._modal.checked.add(cb.dataset.path);
          else this._modal.checked.delete(cb.dataset.path);
        }
      });
      this.syncTreeChecks();
      return;
    }
    if (t.dataset.file !== undefined) {
      if (t.checked) this._modal.checked.add(t.dataset.path);
      else this._modal.checked.delete(t.dataset.path);
      this.syncTreeChecks();
    }
  }

  /** 按子文件勾选情况回算每个目录（含 data 根）的状态：全中勾选、部分半选、全空取消。 */
  syncTreeChecks() {
    const files = [...this.shadowRoot.querySelectorAll("input[data-file]")];
    if (!files.length) return;
    this.shadowRoot.querySelectorAll("input[data-dir]").forEach((dir) => {
      const prefix = dir.dataset.dir + "/";
      const sub = files.filter((f) => f.dataset.path.startsWith(prefix));
      const on = sub.filter((f) => f.checked).length;
      dir.checked = sub.length > 0 && on === sub.length;
      dir.indeterminate = on > 0 && on < sub.length;
    });
  }

  // ---------- 备份操作 ----------

  async deleteBackup(id) {
    if (!confirm("确定从七牛云删除该备份吗？此操作不可恢复。")) return;
    const data = await this.api("/delete", { method: "POST", body: JSON.stringify({ backup_id: id }) });
    this._msg = data.error
      ? { text: "删除失败：" + data.error, isErr: true }
      : { text: "备份已删除", isErr: false };
    this.loadList();
  }

  async cleanup() {
    const data = await this.api("/cleanup", { method: "POST", body: "{}" });
    this._msg = data.error
      ? { text: "清理失败：" + data.error, isErr: true }
      : { text: "临时文件已清理", isErr: false };
    this.render();
  }

  async fullRestore(id, isProtected) {
    let password = null;
    if (isProtected) {
      password = prompt("该备份已加密，请输入备份密码：");
      if (password === null) return;
    }
    if (!confirm("整包还原将用云端备份覆盖当前系统（含插件与数据库），Home Assistant 会自动重启，确定继续吗？")) return;
    const data = await this.api("/restore_full", {
      method: "POST",
      body: JSON.stringify({ backup_id: id, password: password }),
    });
    if (data.error) {
      this._msg = { text: "整包还原启动失败：" + data.error, isErr: true };
    } else {
      this._msg = { text: "整包还原已开始，Home Assistant 将自动重启，请稍后刷新页面。", isErr: false };
    }
    this.render();
  }

  // ---------- 选择性还原弹窗 ----------

  async selectRestore(id) {
    clearInterval(this._pollTimer);
    this._modal = { backupId: id, phase: "prepare", tree: null, checked: new Set(), task: null };
    this.renderModal();
    const data = await this.api("/prepare", { method: "POST", body: JSON.stringify({ backup_id: id }) });
    if (data.error) {
      this._modal.phase = "error";
      this._modal.error = data.error;
      this.renderModal();
      return;
    }
    this.pollTask(data.task_id);
  }

  pollTask(taskId) {
    clearInterval(this._pollTimer);
    this._pollTimer = setInterval(async () => {
      if (!this._modal) { clearInterval(this._pollTimer); return; }
      const task = await this.api("/task/" + taskId);
      if (task.error && task.status === undefined) {
        clearInterval(this._pollTimer);
        this._modal.phase = "error";
        this._modal.error = task.error;
        this.renderModal();
        return;
      }
      this._modal.task = task;
      if (task.status === "done" || task.status === "error") {
        clearInterval(this._pollTimer);
      }
      if (task.status === "done" && this._modal.phase === "prepare") {
        if (task.protected) {
          this._modal.phase = "protected";
          this._modal.note = task.message;
        } else {
          this._modal.tree = task.tree || [];
          this._modal.phase = "select";
        }
        this.renderModal();
      } else if (task.status === "done" && this._modal.phase === "restore") {
        this._modal.phase = "done";
        this._modal.result = task;
        this.renderModal();
      } else if (task.status === "error") {
        this._modal.phase = "error";
        this._modal.error = task.error || "任务失败";
        this.renderModal();
      } else {
        this.updateTaskUI();
      }
    }, 1500);
  }

  updateTaskUI() {
    const task = (this._modal && this._modal.task) || {};
    const statusEl = this.shadowRoot.getElementById("taskStatus");
    const barEl = this.shadowRoot.getElementById("taskBar");
    if (statusEl) statusEl.textContent = task.error ? "出错：" + task.error : (task.message || "");
    if (barEl) barEl.style.width = (task.progress || 0) + "%";
  }

  async startRestore() {
    const m = this._modal;
    if (!m) return;
    if (!m.checked.size) {
      alert("请先勾选要还原的文件或文件夹");
      return;
    }
    m.phase = "restore";
    m.task = null;
    this.renderModal();
    const data = await this.api("/restore", {
      method: "POST",
      body: JSON.stringify({ backup_id: m.backupId, files: Array.from(m.checked) }),
    });
    if (data.error) {
      m.phase = "error";
      m.error = data.error;
      this.renderModal();
      return;
    }
    this.pollTask(data.task_id);
  }

  closeModal() {
    clearInterval(this._pollTimer);
    this._modal = null;
    this.renderModal();
  }

  renderModal() {
    const box = this.shadowRoot.getElementById("modalBox");
    if (!box) return;
    box.innerHTML = this.renderModalHtml();
  }

  renderModalHtml() {
    if (!this._modal) return "";
    const m = this._modal;
    let body = "";
    let foot = "";
    if (m.phase === "prepare" || m.phase === "restore") {
      const t = m.task || {};
      body = `<div class="status" id="taskStatus">${esc(t.error ? "出错：" + t.error : t.message || "准备中...")}</div>
        <div class="bar"><div id="taskBar" style="width:${t.progress || 0}%"></div></div>`;
      foot = `<button class="btn neutral" data-action="close-modal">取消</button>`;
    } else if (m.phase === "protected") {
      body = `<div class="note">${esc(m.note)}</div>`;
      foot = `<button class="btn" data-action="close-modal">关闭</button>`;
    } else if (m.phase === "select") {
      body = `<div id="treeBox">
          ${this.renderTree()}</div>
        <div class="hint">勾选的文件会还原到 ${esc(this._configDir())} 下对应位置，同名文件将被直接覆盖。完成后可点击右上角扫帚图标清理临时文件释放空间。</div>`;
      foot = `<button class="btn neutral" data-action="close-modal">取消</button>
        <button class="btn" data-action="do-restore">开始还原</button>`;
    } else if (m.phase === "done") {
      body = `<div class="note">${esc(m.result ? m.result.message : "还原完成")}</div>`;
      foot = `<button class="btn" data-action="close-modal">完成</button>`;
    } else if (m.phase === "error") {
      body = `<div class="note err">出错：${esc(m.error)}</div>`;
      foot = `<button class="btn neutral" data-action="close-modal">关闭</button>`;
    }
    return `<div class="modal"><div class="dialog">
      <div class="dialog-head">
        <div class="dialog-title">还原备份</div>
        <button class="icon-btn" data-action="close-modal" title="关闭" aria-label="关闭">${icon("close")}</button>
      </div>
      <div class="dialog-body">${body}</div>
      <div class="dialog-foot">${foot}</div>
    </div></div>`;
  }

  renderTree() {
    // 备份内层归档顶层就是 data（即 /config），所以直接以 data 为根展示，勾 data 等于整个 /config
    const files = (this._modal.tree || [])
      .filter((f) => !f.is_dir && f.name)
      .map((f) => ({ raw: f.name, path: f.name, size: f.size }));
    const root = { dirs: {}, files: [] };
    files.forEach((f) => {
      const parts = f.path.split("/");
      let node = root;
      for (let i = 0; i < parts.length - 1; i++) {
        const name = parts[i];
        if (!node.dirs[name]) node.dirs[name] = { dirs: {}, files: [] };
        node = node.dirs[name];
      }
      node.files.push(f);
    });
    const INDENT = 14;
    const renderNode = (node, prefix, depth) => {
      let html = "";
      const pad = `padding-left:${depth * INDENT}px`;
      Object.keys(node.dirs).sort().forEach((name) => {
        const full = prefix ? prefix + "/" + name : name;
        html += `<details${depth === 0 ? " open" : ""}><summary style="${pad}"><input type="checkbox" data-dir="${escAttr(full)}">${icon("folder", 16)}<span class="dname">${esc(name)}/</span></summary>
          ${renderNode(node.dirs[name], full, depth + 1)}</details>`;
      });
      node.files.sort((a, b) => (a.path < b.path ? -1 : 1)).forEach((f) => {
        const checked = this._modal.checked.has(f.raw) ? " checked" : "";
        html += `<label class="file-row" style="${pad}"><input type="checkbox" data-file data-path="${escAttr(f.raw)}"${checked}>
          <span></span><span class="fname">${esc(f.path.split("/").pop())}</span><span class="fsize">${fmtSize(f.size)}</span></label>`;
      });
      return html;
    };
    if (!files.length) return '<div class="empty">备份中没有可用文件</div>';
    return renderNode(root, "", 0);
  }
}

// 模块可能因 URL 变化被再次加载（旧模块已定义过），重复 define 会抛错，这里做幂等
if (!customElements.get("cloud_backup-panel")) {
  customElements.define("cloud_backup-panel", CloudBackupPanel);
}
