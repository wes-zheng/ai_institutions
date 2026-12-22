let active = null;

export function stopCamera() {
  if (!active) return;
  const { stream, socket, video } = active;
  active = null;
  socket?.close();
  stream?.getTracks().forEach(track => track.stop());
  video.srcObject = null;
}

function transmitFrames(camera) {
  const { video, socket } = camera;
  const canvas = document.createElement("canvas");
  const messageLimit = location.hostname.endsWith(".hostc.app") ? 1024 * 1024 : Infinity;
  let lastPreview = -Infinity;
  let busy = false;

  async function frame(now) {
    if (active !== camera) return;
    video.requestVideoFrameCallback(frame);
    const request = camera.request;
    if (busy || socket.readyState !== WebSocket.OPEN || socket.bufferedAmount > 256 * 1024) return;
    if (!request && now - lastPreview < 200) return;
    if (!video.videoWidth || !video.videoHeight || video.paused) return;
    if (request) camera.request = null;
    else lastPreview = now;
    const scale = Math.min(1, (request ? 1600 : 640) / Math.max(video.videoWidth, video.videoHeight));
    canvas.width = Math.round(video.videoWidth * scale);
    canvas.height = Math.round(video.videoHeight * scale);
    canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
    busy = true;
    try {
      for (const quality of request ? [0.9, 0.7, 0.5, 0.3] : [0.58]) {
        const blob = await new Promise(resolve => canvas.toBlob(resolve, "image/jpeg", quality));
        if (active !== camera || !blob || socket.readyState !== WebSocket.OPEN) return;
        const message = request ? new Blob([request, blob]) : blob;
        if (message.size > messageLimit) continue;
        socket.send(message);
        break;
      }
    } finally {
      busy = false;
    }
  }
  video.requestVideoFrameCallback(frame);
}

export async function startCamera({
  video = document.createElement("video"),
  token = "",
  facingMode,
  onSession = () => {},
  onStatus = () => {},
} = {}) {
  stopCamera();
  const camera = { video };
  active = camera;
  const stop = message => {
    if (active !== camera) return;
    stopCamera();
    onStatus(message, false);
  };
  try {
    if (!navigator.mediaDevices?.getUserMedia || !video.requestVideoFrameCallback) {
      throw new Error("Open the camera page in a current browser using HTTPS or localhost.");
    }
    video.muted = true;
    video.playsInline = true;
    const stream = await navigator.mediaDevices.getUserMedia({
      video: { width: { ideal: 1600 }, height: { ideal: 1200 }, facingMode },
      audio: false,
    });
    if (active !== camera) {
      stream.getTracks().forEach(track => track.stop());
      return;
    }
    camera.stream = stream;
    const track = stream.getVideoTracks()[0];
    track.onended = () => stop("Camera disconnected. Resume to reconnect.");
    track.onmute = () => stop("Camera paused. Resume to reconnect.");
    video.srcObject = stream;
    await video.play();
    if (active !== camera) return;

    const protocol = location.protocol === "https:" ? "wss" : "ws";
    const socket = new WebSocket(`${protocol}://${location.host}/camera/stream`);
    camera.socket = socket;
    socket.onopen = () => { if (token) socket.send(token); };
    socket.onclose = event => {
      if (event.code === 1008) stop("Pairing expired. Scan a new QR code from the dashboard.");
      else if (event.code === 1013) stop("Previous camera connection still active. Wait a moment, then resume.");
      else stop("Connection closed. Resume to reconnect.");
    };
    socket.onmessage = event => {
      if (active !== camera) return;
      const message = JSON.parse(event.data);
      if (message.type === "ready") {
        if (message.session) onSession(message.session);
        onStatus("Live", true);
        transmitFrames(camera);
      } else if (message.type === "capture") {
        camera.request = message.id;
      }
    };
  } catch (error) {
    if (active !== camera) return;
    stopCamera();
    if (error.name === "NotAllowedError") {
      throw new Error("Allow camera access in your browser settings, then try again.");
    }
    throw error;
  }
}

function setupPhone() {
  let token = location.hash.slice(1);
  history.replaceState(null, "", location.pathname);
  const video = document.querySelector("video");
  const status = document.querySelector("#status");
  const start = document.querySelector("#start");
  const flip = document.querySelector("#flip");
  let facingMode = "environment";
  let live = false;

  function show(message, connected) {
    live = connected;
    status.textContent = message;
    document.body.classList.toggle("live", live);
    start.disabled = !token;
    start.textContent = live ? "Pause camera" : "Resume camera";
    flip.disabled = !live;
  }

  async function begin() {
    show("Connecting…", false);
    start.disabled = true;
    try {
      await startCamera({
        video, token, facingMode, onStatus: show,
        onSession: session => { token = session; },
      });
    } catch (error) {
      show(error.message, false);
    }
  }

  function pause() {
    stopCamera();
    show("Camera paused", false);
  }

  if (!token) show("Scan a new QR code from the dashboard to connect.", false);
  start.onclick = () => live ? pause() : begin();
  flip.onclick = () => {
    facingMode = facingMode === "environment" ? "user" : "environment";
    begin();
  };
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && token) pause();
  });
  window.addEventListener("pagehide", pause);
}

if (document.body.dataset.phone !== undefined) setupPhone();
