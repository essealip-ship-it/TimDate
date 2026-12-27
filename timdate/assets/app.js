"use strict";

const $ = (id) => document.getElementById(id);
let role = "student";
let busy = false;
let timer;

function notify(message) {
  $("toast").textContent = message;
  $("toast").hidden = false;
  clearTimeout(timer);
  timer = setTimeout(() => { $("toast").hidden = true; }, 4000);
}

function showText(text) {
  const target = $("bubble");
  target.replaceChildren();
  // Only the three inline tags used by the bot are allowed in the demo.
  const parsed = new DOMParser().parseFromString(text, "text/html");
  for (const piece of parsed.body.childNodes) {
    if (["B","I","CODE"].includes(piece.nodeName)) {
      const tag = document.createElement(piece.nodeName.toLowerCase());
      tag.textContent = piece.textContent;
      target.append(tag);
    } else {
      target.append(document.createTextNode(piece.textContent));
    }
  }
}

function render(page) {
  if (page.notice) notify(page.notice);
  if (page.calendar) {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([page.calendar], {type:"text/calendar;charset=utf-8"}));
    link.download = "timdate.ics";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 5000);
  }
  if (!page.text) return;
  showText(page.text);
  const buttons = $("buttons");
  buttons.replaceChildren();
  for (const row of page.rows) {
    const group = document.createElement("div");
    for (const item of row) {
      const control = document.createElement(item.url ? "a" : "button");
      if (item.url) {
        control.href = item.url;
        control.target = "_blank";
        control.rel = "noopener noreferrer";
      } else {
        control.type = "button";
        control.onclick = () => post({callback: item.action});
      }
      control.textContent = item.text;
      if (item.style) control.className = item.style;
      group.append(control);
    }
    buttons.append(group);
  }
  $("message").placeholder = page.prompt || "Сообщение";
  $("composer").classList.toggle("await", !!page.prompt);
  $("chat").scrollTop = 0;
  if (page.prompt && window.matchMedia("(pointer:fine)").matches) {
    $("message").focus({preventScroll: true});
  }
}

async function post(data) {
  if (busy) return;
  busy = true;
  $("content").setAttribute("aria-busy","true");
  try {
    const response = await fetch("/chat", {
      method:"POST", headers:{"Content-Type":"application/json"},
      body:JSON.stringify({role, ...data})
    });
    if (!response.ok) throw new Error();
    render(await response.json());
    $("message").value = "";
  } catch {
    notify("Нет связи с демо. Проверь, запущен ли локальный сервер.");
  } finally {
    busy = false;
    $("content").removeAttribute("aria-busy");
  }
}

function switchRole(next, reset = false) {
  if (busy) return;
  role = next;
  $("student").setAttribute("aria-pressed", String(role === "student"));
  $("moderator").setAttribute("aria-pressed", String(role === "moderator"));
  $("tip").textContent = role === "student"
    ? "Предложи проект и переключись на модератора, чтобы проверить свою заявку."
    : "Открой заявки, проверь описание и опубликуй проект. Затем посмотри на него глазами студента.";
  post({text: role === "student" ? "/start" : "/moderation", reset});
}

$("composer").onsubmit = (event) => {
  event.preventDefault();
  const text = $("message").value.trim();
  if (text) post({text});
  else $("message").focus();
};
$("student").onclick = () => switchRole("student");
$("moderator").onclick = () => switchRole("moderator");
$("menu").onclick = () => post({text:"/start"});
$("help").onclick = () => post({text:"/help"});
$("reset").onclick = () => { $("restart").returnValue = ""; $("restart").showModal(); };
$("restart").onclose = () => {
  if ($("restart").returnValue === "reset") switchRole("student", true);
};

switchRole("student");
