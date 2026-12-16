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
  const monitor=conversation.monitor;
  $("run-activity").replaceChildren();
  for(const activity of monitor?.activity || []) {
    const row=document.createElement("li");row.textContent=(activity.finished?"已返回":"结果待确认")+" · "+activity.tool+(activity.document?" · "+activity.document:"");$("run-activity").append(row);
  }

  $("run-monitor").textContent=monitor ?
    (monitor.model_active ? "正在调用模型" : monitor.tool ? "正在执行："+monitor.tool : "任务："+(statuses[monitor.status]||monitor.status))+
    " · 决策 "+monitor.steps+" 次 · 模型调用 "+monitor.model_calls+" 次 · 累计模型耗时 "+(monitor.model_elapsed_ms/1000).toFixed(1)+" 秒 · 已报告输入/输出 token："+monitor.prompt_tokens+" / "+monitor.completion_tokens+
    (monitor.usage_known_calls<monitor.model_calls ? "（部分调用用量未知，不代表零消耗）" : "") : "";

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
const workspaceOffsets = new Map();
let workspaceSignature = "";
let activeDocument = null;
const phases = {ready:"准备",planning:"规划",artifact:"写作",reviewing:"检查",revising:"修订",reviewed:"检查通过",review_failed:"草稿待修订，检查未通过",completed:"完成",failed:"失败",cancelled:"已停止",interrupted:"服务中断，请先核对已保存成果",exhausted:"达到限额",needs_review:"执行结果待核对，请勿直接重跑原任务",blocked:"被拦截"};
async function refreshWorkspace(id) {
  if (workspaceBusy) return;
  workspaceBusy = true;
  try {
    const offset=workspaceOffsets.get(id)||0;
    const base="/api/conversations/"+id;
    const w=offset ? await api(base+"/actions",{method:"POST",body:JSON.stringify({
      action:"workspace_page",arguments:{offset}})}) : await api(base+"/workspace");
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
      (review.summary || "") + " " + (review.issues || []).join("；") : "";
    const nav=$("workspace-pages");
    nav.replaceChildren();
    if (w.paging && (offset || w.paging.next !== null)) {
      const counts=w.paging.counts;
      nav.append("第 "+(offset/20+1)+" 页 · 文档 "+counts.documents+" · 记忆 "+counts.memories+" · 章节 "+counts.chapters+" ");
      for(const [label,target] of [["上一页",offset-20],["下一页",w.paging.next]]) {
        const button=document.createElement("button");
        button.type="button"; button.textContent=label;
        button.disabled=target===null || target<0;
        button.onclick=()=>{workspaceOffsets.set(id,target);refreshWorkspace(id);};
        nav.append(button);
      }
    }
    renderProjectMemory(id,w);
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


function renderProjectMemory(id, workspace) {
  const progress = $("project-progress"), memories = $("project-memories");
  progress.replaceChildren(); memories.replaceChildren();
  renderCanon(id,workspace.canon);
  if (!workspace.memories) return;
  const heading=document.createElement("h3");heading.textContent="章节进度";progress.append(heading);
  for (const chapter of workspace.progress?.chapters || []) {
    const row=document.createElement("p");
    row.textContent=chapter.name+" · "+(chapter.status==="completed" ? "已完成 v"+chapter.document_revision : chapter.status==="needs_review" ? "正文已变，需重新检查" : "待创作");
    progress.append(row);
  }
  const title=document.createElement("h3");title.textContent="项目记忆 · 设定、时间线与伏笔";memories.append(title);
  if (!workspace.memories.length && !workspace.paging?.counts.memories) {
    const empty=document.createElement("p");empty.textContent="创作时智能体会从文档中提取记忆。也可以发送“整理人物、伏笔和章节摘要”。";memories.append(empty);
  }
  const kinds={character:"人物",world:"世界观",timeline:"时间线",foreshadow:"伏笔",summary:"章节摘要"};
  for (const item of workspace.memories) {
    const panel=document.createElement("details"), summary=document.createElement("summary");
    summary.textContent=(kinds[item.kind]||item.kind)+" · "+item.name+" · v"+item.revision+(item.locked?" · 已锁定":"")+(item.proposal?" · 有变更建议":"");
    const source=document.createElement("p");source.textContent="来源："+item.source+" v"+item.source_revision+(item.stale_source?"（来源已有新版，请重新核对）":"");
    const content=document.createElement("textarea");content.value=item.content;content.maxLength=4000;content.rows=6;content.style.width="100%";content.setAttribute("aria-label",item.name+"记忆内容");
    const label=document.createElement("label"),lock=document.createElement("input");lock.type="checkbox";lock.checked=item.locked;label.append(lock,document.createTextNode("锁定，模型只能提出变更建议"));
    const save=document.createElement("button");save.textContent="保存设定";save.disabled=Boolean(state.conversation?.active_message_id);
    const feedback=document.createElement("p");feedback.setAttribute("role","status");
    save.onclick=async()=>{
      save.disabled=true;
      try {
        await api("/api/conversations/"+id+"/actions",{method:"POST",body:JSON.stringify({action:"edit_memory",arguments:{name:item.name,expected_revision:item.revision,content:content.value,locked:lock.checked}})});
        workspaceSignature="";await refreshWorkspace(id);
      } catch(error) {feedback.textContent=error.message;save.disabled=false;}
    };
    panel.append(summary,source,content,label);
    if(item.proposal) {
      const proposal=document.createElement("p");proposal.textContent="模型建议（尚未生效）："+item.proposal.content;
      const use=document.createElement("button");use.textContent="将建议填入编辑框";use.onclick=()=>{content.value=item.proposal.content;};
      panel.append(proposal,use);
    }
    panel.append(save,feedback);memories.append(panel);
  }
}

function renderCanon(id, canon) {
 const root=$("project-canon");root.replaceChildren();if(!canon)return;
 const title=document.createElement("h3");title.textContent="正式故事事实 · v"+canon.revision;root.append(title);
 const note=document.createElement("p");note.textContent="下方草稿记忆不等于正式事实。验收前请核对原文、任务卡和候选变化；模型审稿不保证事实正确。";root.append(note);
 async function action(name,args,button){
  button.disabled=true;
  try {await api("/api/conversations/"+id+"/actions",{method:"POST",body:JSON.stringify({action:name,arguments:args})});workspaceSignature="";await refreshWorkspace(id);}
  catch(error){notice(error.message);button.disabled=false;}
 }
 for(const fact of canon.facts){
  const row=document.createElement("p");row.textContent=fact.entity+" / "+fact.attribute+(fact.target?" → "+fact.target:fact.target===null?"（已解除）":"")+"："+fact.value+"（第"+fact.valid_from+"章起，来源 "+fact.source+" v"+fact.source_revision+"）"+(fact.stale_source?"【来源已修改，需重新核对】":"");
  const button=document.createElement("button");button.textContent=fact.locked?"解锁事实":"锁定事实";button.disabled=Boolean(state.conversation?.active_message_id);
  button.onclick=()=>action("lock_fact",{id:fact.id,expected_revision:canon.revision,locked:!fact.locked},button);row.append(button);root.append(row);
 }
 for(const candidate of canon.candidates){
  const card=canon.cards.find(c=>c.name===candidate.name);
  const panel=document.createElement("details"),label=document.createElement("summary");label.textContent=candidate.name+" · 候选 v"+candidate.revision;
  const body=document.createElement("pre");body.style.whiteSpace="pre-wrap";body.textContent="任务卡目标："+(card?.goal||"")+"\n约束："+(card?.constraints||"")+"\n正文版本："+candidate.document_revision+"\n候选事实：\n"+JSON.stringify(candidate.facts,null,2);
  const accepted=canon.accepted.some(a=>a.name===candidate.name&&a.candidate_revision===candidate.revision);
  const button=document.createElement("button");button.textContent=accepted?"已验收":"确认验收并提交正式事实";button.disabled=accepted||Boolean(state.conversation?.active_message_id);
  button.onclick=()=>action("accept_chapter",{name:candidate.name,candidate_revision:candidate.revision},button);
  panel.append(label,body,button);root.append(panel);
 }
 renderGraph(root,id);
}

function renderGraph(root,id) {
 const box=document.createElement("details");
 box.className="story-graph";
 box.innerHTML=`<summary>知识图谱与时间线</summary>
   <form>
    <label>截至第 <input name="chapter" type="number" min="0" step="1" placeholder="最新"> 章</label>
    <label>实体 ID <input name="entity" placeholder="全部，如 linyu" maxlength="64" pattern="[a-z][a-z0-9_\\-]{0,63}"></label>
    <select name="mode" aria-label="查询范围"><option value="current">当章状态</option><option value="history">变更历史</option></select>
    <button>查询图谱</button>
   </form><div aria-live="polite"></div>`;
 root.append(box);
 const form=box.querySelector("form"), output=box.querySelector("div");
 let serial=0;
 async function show(query, offset=0) {
  const token=++serial;
  output.textContent="正在读取已验收事实…";
  try {
   const result=await api("/api/conversations/"+id+"/actions",{method:"POST",
    body:JSON.stringify({action:"query_graph",arguments:{...query,offset}})});
   if(token!==serial || !box.isConnected) return;
   output.textContent=result.total?"共 "+result.total+" 条 · 正式库 v"+result.canon_revision:"此范围没有已验收的事实。";
   for(const f of result.items) {
    const row=document.createElement("article");
    const heading=document.createElement("strong");
    heading.textContent=f.entity+" / "+f.attribute+(f.target?" → "+f.target:f.target===null?"（已解除）":"")+" · "+f.value;
    const period=document.createElement("div");
    period.textContent="第 "+f.valid_from+" 章"+(f.valid_until?" 至第 "+(f.valid_until-1)+" 章":"起")+" · "+f.source+" v"+f.source_revision+(f.locked?" · 已锁定":"")+(f.stale_source?" · 来源已修改，请核对":"");
    const quote=document.createElement("q");
    quote.textContent=f.quote;
    row.append(heading,period,quote);
    output.append(row);
   }
   for(const [label,start] of [["回到首条",offset?0:null],["查看更多",result.next_offset]]) {
    if(start===null) continue;
    const button=document.createElement("button");
    button.textContent=label;
    button.onclick=()=>show(query,start);
    output.append(button);
   }
  } catch(error) {if(token===serial) output.textContent=error.message;}
 }
 form.onsubmit=event=>{
  event.preventDefault();
  const fields=new FormData(form);
  show({chapter:Number(fields.get("chapter")||1000000),entity:fields.get("entity")||"*",mode:fields.get("mode")});
 };
}
