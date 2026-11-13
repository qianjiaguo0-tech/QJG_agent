"use strict";
const $ = (id) => document.getElementById(id);
const state = {
  token: null,
  features: [],
  creatingFeature: null,
  renderedFeature: null,
  selected: null,
  conversation: null,
  sending: false,
  drafts: new Map(),
  requests: new Map(),
  rendered: "",
  polling: false,
};
function notice(text) {
  $("notice-text").textContent = text;
  $("notice").hidden = !text;
}
async function api(path, options = {}, retry = true) {
  const response = await fetch(path, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      "X-Chat-Token": state.token || "",
      ...options.headers,
    },
    cache: "no-store",
  });
  let data;
  try {
    data = await response.json();
  } catch {
    throw new Error("本地服务未响应，请检查服务是否仍在运行。");
  }
  if (response.status === 403 && retry && options.method) {
    const config = await api("/api/bootstrap", {}, false);
    state.token = config.token;
    configureFeatures(config.features || []);
    $("model-label").textContent = config.mode === "mock" ? "离线演示" : config.model;
    $("model-note").textContent = config.mode === "mock"
      ? "当前使用演示回复，尚未连接真实 AI 模型。"
      : "当前模型："+config.model+"。发送内容将提交给配置的模型服务。";
    return api(path, options, false);
  }
  if (!response.ok) throw new Error(data.error || "请求失败");
  return data;
}
function closeMenu() {
  $("sidebar").classList.remove("open");
  $("backdrop").hidden = true;
}
function resizeInput() {
  const input = $("message-input");
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 170) + "px";
  $("char-count").textContent =
    input.value.length > 1000 ? input.value.length + " / " + input.maxLength : "";
  updateControls();
}
function updateControls() {
  const busy = !!state.conversation?.active_message_id;
  $("send").hidden = busy;
  $("stop").hidden = !busy;
  $("send").disabled =
    state.sending || !state.token || !$("message-input").value.trim() ||
    (state.selected ? !state.features.some(f=>f.id===state.conversation?.mode) : !state.features.some(f=>!f.creation_form));
  for (const b of document.querySelectorAll("[data-launch-feature]")) b.disabled=state.sending || !state.token;
  for (const button of document.querySelectorAll("[data-feature]"))
    button.disabled = busy || state.sending;
  $("export-feature").disabled = busy || !state.conversation;
}
function renderList(conversations) {
  $("conversation-count").textContent = conversations.length;
  const nav = $("conversation-list");
  nav.replaceChildren();
  if (!conversations.length) {
    const p = document.createElement("p");
    p.className = "empty-list";
    p.textContent = "新的想法，从这里开始。";
    nav.append(p);
    return;
  }
  for (const c of conversations) {
    const button = document.createElement("button");
    button.className =
      "conversation" + (c.id === state.selected ? " active" : "");
    button.title = c.title;
    if (c.id === state.selected) button.setAttribute("aria-current", "true");
    const icon = document.createElement("span");
    icon.className = "bubble";
    icon.textContent = "◷";
    const title = document.createElement("span");
    title.className = "title";
    title.textContent = (state.features.find(f=>f.id===c.mode)?.title || "未启用") + " · " + c.title;
    button.append(icon, title);
    if (c.active_message_id) {
      const dot = document.createElement("span");
      dot.className = "working";
      dot.setAttribute("aria-label", "正在回复");
      button.append(dot);
    }
    button.addEventListener("click", () =>
      selectConversation(c.id).catch((e) => notice(e.message)),
    );
    nav.append(button);
  }
}
async function refreshList() {
  renderList(await api("/api/conversations"));
}
const statuses = {
  queued: "等待回复",
  running: "正在回复",
  cancelled: "已停止",
  failed: "回复失败",
  interrupted: "服务中断",
  exhausted: "达到限额",
  blocked: "已拦截",
  needs_review: "待核对",
};
function renderConversation(conversation) {
  if (conversation.id !== state.selected) return;
  state.conversation = conversation;
  const feature = state.features.find(f=>f.id===conversation.mode);
  $("feature-tools").hidden = !feature || !(feature.workspace || feature.shortcuts.length || conversation.brief);
  $("artifact-workspace").hidden = feature?.workspace !== "documents";
  $("feature-brief").textContent = conversation.brief || "";
  $("feature-limits").textContent = feature?.limits || "";
  $("message-input").maxLength = feature?.max_input || 32000;
  if (state.renderedFeature !== conversation.mode) {
    state.renderedFeature = conversation.mode;
    $("feature-shortcuts").replaceChildren();
    for (const shortcut of feature?.shortcuts || []) {
      const button=document.createElement("button");
      button.dataset.feature=shortcut.prompt;
      button.textContent=shortcut.label;
      button.onclick=()=>{
        if ($("message-input").value.trim()) { notice("请先发送或清空现有草稿。"); return; }
        $("message-input").value=shortcut.prompt;resizeInput();$("message-input").focus();
      };
      $("feature-shortcuts").append(button);
    }
  }
  $("chat-title").textContent = conversation.title;
  if (feature?.workspace === "documents") refreshWorkspace(conversation.id);
  const signature = JSON.stringify(conversation.messages);
  if (signature !== state.rendered) {
    const scroll = $("chat-scroll");
    const nearBottom =
      scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 100;
    const first = !state.rendered;
    state.rendered = signature;
    const container = $("messages");
    container.replaceChildren();
    $("welcome").hidden = conversation.messages.length > 0;
    for (const message of conversation.messages) {
      const pending = ["queued", "running"].includes(message.status);
      const article = document.createElement("article");
      article.className =
        "message " + message.role + (pending ? " pending" : "");
      const head = document.createElement("div");
      head.className = "message-head";
      const avatar = document.createElement("span");
      avatar.className = "message-avatar";
      avatar.textContent = message.role === "user" ? "你" : "✳";
      const name = document.createElement("strong");
      name.textContent = message.role === "user" ? "你" : "QJG";
      const time = document.createElement("time");
      time.dateTime = message.created_at;
      time.textContent = new Date(message.created_at).toLocaleTimeString(
        "zh-CN",
        { hour: "2-digit", minute: "2-digit" },
      );
      head.append(avatar, name, time);
      const content = document.createElement("div");
      content.className = "message-text";
      content.textContent = pending ? "正在生成回复…" : message.content;
      article.append(head, content);
      if (message.role === "assistant") {
        const tools = document.createElement("div");
        tools.className = "message-tools";
        const status = document.createElement("span");
        status.className = "message-state";
        status.textContent = statuses[message.status] || "已完成";
        tools.append(status);
        if (message.content) {
          const copy = document.createElement("button");
          copy.className = "copy";
          copy.textContent = "复制";
          copy.setAttribute("aria-label", "复制回复");
          copy.onclick = async () => {
            try {
              await navigator.clipboard.writeText(message.content);
              copy.textContent = "已复制";
            } catch {
              notice("复制失败，请选择文本手动复制。");
            }
          };
          tools.append(copy);
        }
        article.append(tools);
      }
      container.append(article);
    }
    if (first || nearBottom) scroll.scrollTop = scroll.scrollHeight;
  }
  updateControls();
}
async function selectConversation(id) {
  if (state.selected)
    state.drafts.set(state.selected, $("message-input").value);
  state.selected = id;
  state.conversation = null;
  $("feature-tools").hidden = true;
  state.rendered = "";
  localStorage.setItem("qjg.selected", id);
  $("message-input").value = state.drafts.get(id) || "";
  resizeInput();
  closeMenu();
  const result = await api("/api/conversations/" + id);
  renderConversation(result);
  await refreshList();
}
async function newConversation(mode = "chat") {
  const result = await api("/api/conversations", {
    method: "POST",
    body: JSON.stringify({mode}),
  });
  await selectConversation(result.id);
  $("message-input").focus();
}
async function send(event) {
  event.preventDefault();
  const content = $("message-input").value.trim();
  if (!content || state.sending || state.conversation?.active_message_id)
    return;
  state.sending = true;
  updateControls();
  notice("");
  let id = state.selected;
  try {
    if (!id) {
      const c = await api("/api/conversations", { method: "POST", body: JSON.stringify({mode:state.features.find(f=>!f.creation_form)?.id}) });
      id = c.id;
      state.selected = id;
      localStorage.setItem("qjg.selected", id);
    }
    const previous = state.requests.get(id);
    const request =
      previous?.content === content
        ? previous
        : { content, request_id: crypto.randomUUID() };
    state.requests.set(id, request);
    const result = await api("/api/conversations/" + id + "/messages", {
      method: "POST",
      body: JSON.stringify(request),
    });
    state.requests.delete(id);
    state.drafts.delete(id);
    if (state.selected === id) {
      $("message-input").value = "";
      resizeInput();
      renderConversation(result);
      $("chat-scroll").scrollTop = $("chat-scroll").scrollHeight;
    }
    await refreshList();
  } catch (error) {
    notice(error.message + " 你的输入已保留，可以重试。");
  } finally {
    state.sending = false;
    updateControls();
  }
}
async function poll() {
  if (state.polling || !state.token) return;
  state.polling = true;
  try {
    const id = state.selected;
    if (id) {
      const result = await api("/api/conversations/" + id);
      if (id === state.selected) {
        const changed =
          state.conversation?.active_message_id !== result.active_message_id;
        renderConversation(result);
        if (changed) await refreshList();
        if ($("notice-text").textContent.startsWith("连接已断开")) notice("");
      }
    }
  } catch (error) {
    notice("连接已断开，聊天记录保存在本机。服务恢复后会自动重连。");
  } finally {
    state.polling = false;
  }
}
$("composer").addEventListener("submit", send);
$("message-input").addEventListener("input", () => {
  if (state.selected)
    state.drafts.set(state.selected, $("message-input").value);
  resizeInput();
});
$("message-input").addEventListener("keydown", (event) => {
  if (
    event.key === "Enter" &&
    !event.shiftKey &&
    !event.isComposing &&
    event.keyCode !== 229
  ) {
    event.preventDefault();
    if (!$("send").disabled && !$("send").hidden) $("composer").requestSubmit();
  }
});
$("stop").onclick = async () => {
  const id = state.selected;
  try {
    const result = await api("/api/conversations/" + id + "/cancel", {
      method: "POST",
      body: "{}",
    });
    renderConversation(result);
    await refreshList();
  } catch (error) {
    notice(error.message);
  }
};
$("dismiss-notice").onclick = () => notice("");
$("menu").onclick = () => {
  $("sidebar").classList.add("open");
  $("backdrop").hidden = false;
};
$("backdrop").onclick = closeMenu;
for (const button of document.querySelectorAll("[data-prompt]"))
  button.onclick = () => {
    $("message-input").value = button.dataset.prompt;
    resizeInput();
    $("message-input").focus();
  };
async function boot() {
  try {
    const config = await api("/api/bootstrap");
    state.token = config.token;
    configureFeatures(config.features || []);
    $("model-label").textContent = config.mode === "mock" ? "离线演示" : config.model;
    $("model-note").textContent = config.mode === "mock"
      ? "当前使用演示回复，尚未连接真实 AI 模型。"
      : "当前模型："+config.model+"。发送内容将提交给配置的模型服务。";
    const conversations = await api("/api/conversations");
    renderList(conversations);
    const previous = localStorage.getItem("qjg.selected");
    if (conversations.length)
      await selectConversation(
        conversations.some((c) => c.id === previous)
          ? previous
          : conversations[0].id,
      );
    updateControls();
  } catch (error) {
    notice(error.message);
  }
}
boot();
setInterval(poll, 700);

function configureFeatures(features) {
  state.features = features;
  state.renderedFeature = null;
  $("feature-launchers").replaceChildren();
  for (const f of features) {
    const button=document.createElement("button");
    button.className="new-chat";button.dataset.launchFeature=f.id;
    button.textContent="＋ "+f.create_label;
    button.onclick=()=>{
      if (!f.creation_form) { newConversation(f.id).catch(e=>notice(e.message));return; }
      state.creatingFeature=f.id;
      $("feature-heading").textContent=f.create_label;
      $("feature-title-label").textContent=f.title+"名称";
      $("feature-brief-label").textContent=f.brief_label;
      $("feature-input").required=f.brief_required;
      closeMenu();$("feature-dialog").showModal();
    };
    $("feature-launchers").append(button);
  }
}
$("feature-close").onclick = () => $("feature-dialog").close();
$("feature-form").onsubmit = async (event) => {
  event.preventDefault();
  $("feature-create").disabled = true;
  $("feature-error").textContent = "";
  try {
    const result = await api("/api/conversations", {method:"POST", body:JSON.stringify({
      mode:state.creatingFeature, title:$("feature-title").value.trim(), brief:$("feature-input").value.trim()
    })});
    await selectConversation(result.id);
    $("feature-dialog").close();
    $("feature-form").reset();
    $("message-input").placeholder = "选择创作步骤，或直接描述你想写的内容…";
  } catch (error) { $("feature-error").textContent = error.message; }
  finally { $("feature-create").disabled = false; }
};
$("export-feature").onclick = () => {
  const c = state.conversation;
  if (!c) return;
  const text = "# " + c.title + "\n\n## 初始设定\n\n" + c.brief +
    "\n\n## 会话记录\n\n" +
    c.messages.filter(m => m.status === "completed").map(m =>
      "### " + (m.role === "user" ? "用户要求" : "生成内容") + "\n\n" + m.content
    ).join("\n\n---\n\n");
  const url = URL.createObjectURL(new Blob([text], {type:"text/markdown;charset=utf-8"}));
  const a = document.createElement("a");
  a.href = url; a.download = "conversation-" + c.id + ".md"; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};

let workspaceBusy = false;
let workspaceSignature = "";
let activeDocument = null;
const phases = {ready:"准备",planning:"规划",artifact:"写作",reviewing:"检查",revising:"修订",reviewed:"检查通过",review_failed:"草稿待修订，检查未通过",completed:"完成",failed:"失败",cancelled:"已停止",interrupted:"中断，可发送继续",exhausted:"达到限额",needs_review:"执行结果待核对",blocked:"被拦截"};
async function refreshWorkspace(id) {
  if (workspaceBusy) return;
  workspaceBusy = true;
  try {
    const w = await api("/api/conversations/" + id + "/workspace");
    if (state.selected !== id) return;
    const signature = JSON.stringify([id,w]);
    if (signature === workspaceSignature) return;
    workspaceSignature = signature;
    const task = w.tasks[0];
    $("artifact-status").textContent = !w.available ? "离线演示：作品工具未启用" :
      task ? "当前任务：" + (state.features.find(f=>f.id===state.conversation?.mode)?.phase_labels?.[task.phase] || phases[task.phase] || task.phase) : "尚无任务。发送创作目标后，智能体会规划并操作作品。";
    $("artifact-plan").textContent = task?.plan || "";
    const review = task?.reviews.at(-1);
    $("artifact-review").textContent = review ?
      "检查：" + (review.passed ? "通过（模型判断）" : "未通过") + " · " +
      review.summary + " " + review.issues.join("；") : "";
    $("artifact-documents").replaceChildren();
    for (const d of w.documents) {
      const b = document.createElement("button");
      b.textContent = d.name + " · 草稿 v" + d.revision + " · " + d.chars + "字" +
        (d.confirmed_revision ? " · 已确认 v" + d.confirmed_revision : "");
      b.onclick = () => openDocument(id,d.name,0,d.confirmed_revision).catch(e => notice(e.message));
      $("artifact-documents").append(b);
    }
  } catch (error) {
    if (state.selected === id) $("artifact-status").textContent = "作品状态暂不可用：" + error.message;
  } finally { workspaceBusy=false; }
}
async function openDocument(project,name,revision=0,confirmed=0) {
  const d = await api("/api/conversations/" + project + "/actions",
    {method:"POST",body:JSON.stringify({action:"document",arguments:{name,revision}})});
  activeDocument = {...d, project, confirmed, latest:d.versions[0].revision};
  $("document-title").textContent = name;
  $("document-meta").textContent = "当前查看 v" + d.revision + "；最新草稿 v" +
    activeDocument.latest + "；已确认 " + (confirmed ? "v" + confirmed : "无") +
    "。确认会将当前草稿设为确认版本，历史仍保留。";
  $("document-content").textContent = d.content;
  $("document-error").textContent = "";
  $("document-version").replaceChildren();
  for (const v of d.versions) {
    const option = document.createElement("option");
    option.value = v.revision;
    option.textContent = "v" + v.revision + " · " + v.created;
    option.selected = v.revision === d.revision;
    $("document-version").append(option);
  }
  $("document-confirm").disabled = d.revision !== activeDocument.latest;
  $("document-restore").disabled = d.revision === activeDocument.latest;
  if (!$("document-dialog").open) $("document-dialog").showModal();
}
$("document-close").onclick = () => $("document-dialog").close();
$("document-version").onchange = () => {
  const d = activeDocument;
  openDocument(d.project,d.name,Number($("document-version").value),d.confirmed)
    .catch(e => $("document-error").textContent=e.message);
};
async function changeDocument(action) {
  const d=activeDocument;
  try {
    await api("/api/conversations/" + d.project + "/actions",{method:"POST",
      body:JSON.stringify({action,arguments:{name:d.name,expected_revision:d.latest,revision:d.revision}})});
    $("document-dialog").close();
    workspaceSignature="";
    await refreshWorkspace(d.project);
  } catch(e) { $("document-error").textContent=e.message; }
}
$("document-confirm").onclick=()=>changeDocument("confirm");
$("document-restore").onclick=()=>changeDocument("restore");
$("document-download").onclick=()=>{
  const d=activeDocument;
  const url=URL.createObjectURL(new Blob([d.content],{type:"text/plain;charset=utf-8"}));
  const a=document.createElement("a"); a.href=url; a.download=d.name+"-v"+d.revision+".txt"; a.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
};
