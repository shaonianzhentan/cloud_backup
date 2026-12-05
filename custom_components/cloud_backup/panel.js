/* 云备份侧边栏面板（原生 Web Component，无第三方依赖）
 * HA 通过 extra module 加载本文件后，侧边栏面板渲染 <cloud_backup-panel>，
 * 组件从 hass 属性获取 fetchWithAuth 进行接口调用（HA 标准鉴权）。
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

const STYLES = `
:host { display: block; padding: 16px; font-family: var(--paper-font-body1_-_font-family, system-ui, sans-serif); color: var(--primary-text-color, #333); }
.toolbar { display: flex; align-items: center; gap: 12px; margin-bottom: 12px; }
.toolbar h2 { margin: 0; font-size: 18px; flex: 1; }
button { cursor: pointer; border: 1px solid var(--divider-color, #ccc); border-radius: 6px; background: var(--card-bg-color, #fff); color: inherit; padding: 6px 14px; font-size: 13px; }
button.primary { background: var(--primary-color, #03a9f4); border-color: var(--primary-color, #03a9f4); color: var(--text-primary-color, #fff); }
button.danger { background: #f44336; border-color: #f44336; color: #fff; }
.msg { padding: 8px 12px; border-radius: 6px; margin-bottom: 12px; font-size: 13px; }
.msg.ok { background: #e8f5e9; color: #2e7d32; }
.msg.err { background: #ffebee; color: #c62828; }
table { width: 100%; border-collapse: collapse; background: var(--card-bg-color, #fff); border-radius: 8px; overflow: hidden; }
th, td { padding: 10px 12px; text-align: left; font-size: 13px; border-bottom: 1px solid var(--divider-color, #eee); }
th { color: var(--secondary-text-color, #666); font-weight: 500; white-space: nowrap; }
td.ops button { margin-right: 6px; }
.badge { display: inline-block; padding: 1px 8px; border-radius: 10px; font-size: 12px; background: #fff3e0; color: #ef6c00; }
.empty { padding: 30px; text-align: center; color: var(--secondary-text-color, #999); }
.modal { position: fixed; inset: 0; background: rgba(0,0,0,.45); display: flex; align-items: center; justify-content: center; z-index: 999; }
.dialog { background: var(--card-bg-color, #fff); color: inherit; border-radius: 12px; width: min(720px, calc(100vw - 40px)); max-height: calc(100vh - 60px); display: flex; flex-direction: column; padding: 18px; box-sizing: border-box; }
.dialog-title { font-size: 16px; font-weight: 600; margin-bottom: 10px; }
.status { font-size: 13px; color: var(--secondary-text-color, #666); word-break: break-all; margin-bottom: 6px; }
.bar { height: 6px; background: var(--divider-color, #eee); border-radius: 3px; overflow: hidden; }
.bar > div { height: 100%; background: var(--primary-color, #03a9f4); width: 0; transition: width .3s; }
.select-all { display: flex; align-items: center; gap: 6px; margin-bottom: 6px; font-size: 13px; }
#treeBox { flex: 1; overflow: auto; border: 1px solid var(--divider-color, #eee); border-radius: 8px; padding: 8px 12px; margin-bottom: 12px; font-size: 13px; min-height: 200px; }
#treeBox details { margin-left: 14px; }
#treeBox > details { margin-left: 0; }
#treeBox summary { cursor: pointer; padding: 2px 0; }
.file-row { display: flex; align-items: center; gap: 8px; padding: 2px 0 2px 18px; font-size: 13px; }
.file-row .fsize { color: var(--secondary-text-color, #aaa); font-size: 12px; }
.footer { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.footer input { flex: 1; min-width: 180px; padding: 7px 10px; border: 1px solid var(--divider-color, #ccc); border-radius: 6px; font-size: 13px; color: inherit; background: var(--card-bg-color, #fff); }
.hint { font-size: 12px; color: var(--secondary-text-color, #999); margin-top: 8px; width: 100%; }
.subtitle { font-size: 12px; color: var(--secondary-text-color, #999); margin: -4px 0 12px; word-break: break-all; }
.subtitle code { font-family: ui-monospace, SFMono-Regular, Consolas, monospace; }
.note { font-size: 14px; line-height: 1.6; margin: 10px 0 16px; word-break: break-all; }
.note.err { color: #c62828; }
.actions { display: flex; justify-content: flex-end; gap: 10px; }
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
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._backups && !this._loading) {
      this.loadInfo();
      this.loadList();
    } else {
      this.render();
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

  renderMain() {
    const msg = this._msg
      ? `<div class="msg ${this._msg.isErr ? "err" : "ok"}">${esc(this._msg.text)}</div>`
      : "";
    let table;
    if (this._loading) {
      table = `<table><tr><td class="empty">加载中...</td></tr></table>`;
    } else if (!this._backups || !this._backups.length) {
      table = `<table><tr><td class="empty">${this._backups ? "云端暂无备份" : ""}</td></tr></table>`;
    } else {
      const rows = this._backups.map((b) => `
        <tr>
          <td>${esc(b.name)}</td>
          <td>${esc(fmtDate(b.date))}</td>
          <td>${fmtSize(b.size)}</td>
          <td>${esc(b.homeassistant_version || "-")}</td>
          <td>${b.protected ? '<span class="badge">加密</span>' : "-"}</td>
          <td class="ops">
            <button data-action="restore" data-id="${escAttr(b.backup_id)}">选择还原</button>
            <button data-action="restore-full" data-id="${escAttr(b.backup_id)}" data-protected="${b.protected}">整包还原</button>
            <button class="danger" data-action="delete" data-id="${escAttr(b.backup_id)}">删除</button>
          </td>
        </tr>`).join("");
      table = `<table>
        <thead><tr><th>备份名称</th><th>备份时间</th><th>大小</th><th>HA版本</th><th>加密</th><th>操作</th></tr></thead>
        <tbody>${rows}</tbody></table>`;
    }
    const prefix = this._info && this._info.prefix
      ? `<div class="subtitle">本实例：<code>${esc(this._info.prefix)}</code>（UUID ${esc((this._info.instance_uuid || "").slice(0, 8))}，多实例按此目录隔离）</div>`
      : "";
    return `
      <div class="toolbar">
        <h2>云备份（七牛云）</h2>
        <button data-action="cleanup">清理临时文件</button>
        <button class="primary" data-action="refresh">刷新</button>
      </div>
      ${prefix}
      ${msg}${table}`;
  }

  // ---------- 事件 ----------

  handleAction(ds) {
    switch (ds.action) {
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
    if (t.id === "selectAll") {
      this.shadowRoot.querySelectorAll("input[data-file]").forEach((cb) => {
        cb.checked = t.checked;
        if (t.checked) this._modal.checked.add(cb.dataset.path);
        else this._modal.checked.delete(cb.dataset.path);
      });
      return;
    }
    if (t.dataset.dir !== undefined) {
      const prefix = t.dataset.dir + "/";
      this.shadowRoot.querySelectorAll("input[data-file]").forEach((cb) => {
        if (cb.dataset.path.indexOf(prefix) === 0) {
          cb.checked = t.checked;
          if (t.checked) this._modal.checked.add(cb.dataset.path);
          else this._modal.checked.delete(cb.dataset.path);
        }
      });
      return;
    }
    if (t.dataset.file !== undefined) {
      if (t.checked) this._modal.checked.add(t.dataset.path);
      else this._modal.checked.delete(t.dataset.path);
    }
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
    this._modal = { backupId: id, phase: "prepare", tree: null, checked: new Set(), target: "", task: null };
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
    const input = this.shadowRoot.getElementById("target");
    const target = input ? input.value.trim() : (m.target || "");
    m.target = target;
    if (!m.checked.size) {
      alert("请先勾选要还原的文件或文件夹");
      return;
    }
    m.phase = "restore";
    m.task = null;
    this.renderModal();
    const data = await this.api("/restore", {
      method: "POST",
      body: JSON.stringify({ backup_id: m.backupId, files: Array.from(m.checked), target: target }),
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
    if (m.phase === "prepare" || m.phase === "restore") {
      const t = m.task || {};
      body = `<div class="status" id="taskStatus">${esc(t.error ? "出错：" + t.error : t.message || "准备中...")}</div>
        <div class="bar"><div id="taskBar" style="width:${t.progress || 0}%"></div></div>
        ${m.phase === "prepare" ? '<div class="actions" style="margin-top:14px"><button data-action="close-modal">取消</button></div>' : ""}`;
    } else if (m.phase === "protected") {
      body = `<div class="note">${esc(m.note)}</div>
        <div class="actions"><button data-action="close-modal">关闭</button></div>`;
    } else if (m.phase === "select") {
      body = `<label class="select-all"><input type="checkbox" id="selectAll"> 全选</label>
        <div id="treeBox">${this.renderTree()}</div>
        <div class="footer">
          <span>还原到</span>
          <input id="target" placeholder="/config 下的子目录，留空为 /config" value="${escAttr(m.target)}">
          <button data-action="close-modal">取消</button>
          <button class="primary" data-action="do-restore">开始还原</button>
        </div>
        <div class="hint">目标目录仅限 /config 内；同名文件将被直接覆盖。完成后可点击主界面「清理临时文件」释放空间。</div>`;
    } else if (m.phase === "done") {
      body = `<div class="note">${esc(m.result ? m.result.message : "还原完成")}</div>
        <div class="actions"><button class="primary" data-action="close-modal">完成</button></div>`;
    } else if (m.phase === "error") {
      body = `<div class="note err">出错：${esc(m.error)}</div>
        <div class="actions"><button data-action="close-modal">关闭</button></div>`;
    }
    return `<div class="modal"><div class="dialog">
      <div class="dialog-title">还原备份</div>${body}</div></div>`;
  }

  renderTree() {
    const files = (this._modal.tree || []).filter((f) => !f.is_dir && f.name);
    const root = { dirs: {}, files: [] };
    files.forEach((f) => {
      const parts = f.name.split("/");
      let node = root;
      for (let i = 0; i < parts.length - 1; i++) {
        const name = parts[i];
        if (!node.dirs[name]) node.dirs[name] = { dirs: {}, files: [] };
        node = node.dirs[name];
      }
      node.files.push(f);
    });
    const renderNode = (node, prefix, depth) => {
      let html = "";
      Object.keys(node.dirs).sort().forEach((name) => {
        const full = prefix ? prefix + "/" + name : name;
        html += `<details${depth === 0 ? " open" : ""}><summary>📁 ${esc(name)}/</summary>
          <label class="file-row"><input type="checkbox" data-dir="${escAttr(full)}">（整个目录）</label>
          ${renderNode(node.dirs[name], full, depth + 1)}</details>`;
      });
      node.files.sort((a, b) => (a.name < b.name ? -1 : 1)).forEach((f) => {
        const checked = this._modal.checked.has(f.name) ? " checked" : "";
        html += `<label class="file-row"><input type="checkbox" data-file data-path="${escAttr(f.name)}"${checked}>
          <span>${esc(f.name.split("/").pop())}</span><span class="fsize">${fmtSize(f.size)}</span></label>`;
      });
      return html;
    };
    if (!files.length) return '<div class="empty">备份中没有可用文件</div>';
    return renderNode(root, "", 0);
  }
}

customElements.define("cloud_backup-panel", CloudBackupPanel);
