// AX4LAB owns the tab and the lesson URL. Jupyter owns its editor and kernels.
"use strict";
const frame = document.querySelector("iframe");
const progress = document.getElementById("progress");
const retry = document.getElementById("retry");
const lesson = () => /^#[1-9]\d?$/.test(location.hash) ? location.hash : "#1";
let origin, timer;
function navigate() {
  if (origin) frame.contentWindow.postMessage({type:"lesson", hash:lesson()}, origin);
}
window.addEventListener("hashchange", navigate);
window.addEventListener("message", event => {
  if (event.source !== frame.contentWindow || event.origin !== origin) return;
  if (event.data?.type === "ready") {
    clearTimeout(timer);
    document.querySelector("main").hidden = true;
    frame.hidden = false;
    navigate();
  } else if (event.data?.type === "lesson" && /^#[1-9]\d?$/.test(event.data.hash)) {
    history.replaceState(null, "", event.data.hash);
  }
});
function failed(message) {
  progress.textContent = message;
  retry.hidden = false;
}
async function openWorkshop() {
  retry.hidden = true;
  progress.textContent = "Starting the notebook workspace…";
  try {
    const response = await fetch("/api/tutorials/workshop/open", {method:"POST"});
    const data = await response.json();
    if (!response.ok) return failed(data.detail || "Unable to open this workspace.");
    origin = new URL(data.url).origin;
    frame.src = data.url + lesson();
    timer = setTimeout(() => failed("The notebook has not connected. Check the local Jupyter session."), 20000);
  } catch {
    failed("Cannot reach AX4LAB. Reconnect and try again.");
  }
}
retry.onclick = openWorkshop;
openWorkshop();
