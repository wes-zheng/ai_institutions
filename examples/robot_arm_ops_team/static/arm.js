// The bundled follower GLB is a single chain in base-to-jaw order.
// Each joint turns around its local Z axis after the URDF origin transform.
function pose(links, joints, view) {
  let transform = view;
  const bounds = { left: Infinity, right: -Infinity, top: -Infinity, bottom: Infinity };
  for (const link of links) {
    const value = joints[link.name]?.position;
    // The jaw percentage spans the model's nominal -10° to 100° hinge range
    const degrees = link.name === "gripper" ? (value ?? 50) * 1.1 - 10 : value ?? 0;
    transform = transform.multiply(link.origin).rotateSelf(degrees);
    link.pose = transform;
    for (const corner of link.corners) {
      const {x, y} = transform.transformPoint(corner);
      bounds.left = Math.min(bounds.left, x);
      bounds.right = Math.max(bounds.right, x);
      bounds.top = Math.max(bounds.top, y);
      bounds.bottom = Math.min(bounds.bottom, y);
    }
  }
  return bounds;
}

function model(gl, bytes) {
  const headerLength = new DataView(bytes).getUint32(12, true);
  const scene = JSON.parse(new TextDecoder().decode(new Uint8Array(bytes, 20, headerLength)));
  const binary = new Uint8Array(bytes, 28 + headerLength);
  function buffer(target, index) {
    const accessor = scene.accessors[index];
    const {byteOffset, byteLength} = scene.bufferViews[accessor.bufferView];
    gl.bindBuffer(target, gl.createBuffer());
    gl.bufferData(target, binary.subarray(byteOffset, byteOffset + byteLength), gl.STATIC_DRAW);
    return accessor;
  }

  return scene.nodes.map(node => {
    const corners = [];
    const parts = scene.meshes[node.mesh].primitives.map(part => {
      const vao = gl.createVertexArray();
      gl.bindVertexArray(vao);
      const {min, max} = buffer(gl.ARRAY_BUFFER, part.attributes.POSITION);
      gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);
      gl.enableVertexAttribArray(0);
      buffer(gl.ARRAY_BUFFER, part.attributes.COLOR_0);
      gl.vertexAttribPointer(1, 4, gl.UNSIGNED_BYTE, true, 0, 0);
      gl.enableVertexAttribArray(1);
      const {count} = buffer(gl.ELEMENT_ARRAY_BUFFER, part.indices);
      for (const x of [min[0],max[0]]) for (const y of [min[1],max[1]]) {
        for (const z of [min[2],max[2]]) corners.push({x, y, z});
      }
      return {vao, count, servo: part.material === 1};
    });
    return {name: node.name, origin: new DOMMatrix(node.matrix), parts, corners};
  });
}

function renderer(gl, bytes) {
  const links = model(gl, bytes);
  const program = gl.createProgram();
  function shader(type, source) {
    const stage = gl.createShader(type);
    gl.shaderSource(stage, source);
    gl.compileShader(stage);
    gl.attachShader(program, stage);
    gl.deleteShader(stage);
  }
  shader(gl.VERTEX_SHADER, `#version 300 es
    layout(location=0) in vec3 position;
    layout(location=1) in vec4 shade;
    uniform mat4 pose, projection;
    out vec3 point;
    out float ambient;
    void main() {
      point = (pose * vec4(position, 1.)).xyz;
      ambient = sqrt(shade.r);
      gl_Position = projection * vec4(point, 1.);
    }`);
  shader(gl.FRAGMENT_SHADER, `#version 300 es
    precision highp float;
    in vec3 point;
    in float ambient;
    uniform vec3 color;
    out vec4 pixel;
    void main() {
      vec3 normal = normalize(cross(dFdx(point), dFdy(point)));
      vec3 light = normalize(vec3(-.46, .82, .62));
      float diffuse = max(0., dot(light, normal));
      float sheen = pow(max(0., dot(normal, normalize(light + vec3(0., 0., 1.)))), 18.);
      vec3 lit = color * (.61 + .47 * diffuse + .10 * normal.y) + .16 * sheen;
      pixel = vec4(lit * ambient, 1.);
    }`);
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program));
  gl.useProgram(program);
  gl.enable(gl.DEPTH_TEST);
  const uniform = name => gl.getUniformLocation(program, name);
  const projection = uniform("projection"), matrix = uniform("pose"), color = uniform("color");

  return (joints, highlightedJoints, yaw, pitch) => {
    const canvas = gl.canvas;
    const {width, height} = canvas.getBoundingClientRect();
    if (!width || !height || !joints) return;
    const ratio = Math.min(2, window.devicePixelRatio || 1);
    if (canvas.width !== Math.round(width * ratio)) canvas.width = Math.round(width * ratio);
    if (canvas.height !== Math.round(height * ratio)) canvas.height = Math.round(height * ratio);
    const view = new DOMMatrix().rotateSelf(pitch, 0, 0).rotateSelf(0, yaw, 0);
    const {left, right, top, bottom} = pose(links, joints, view);
    const zoom = Math.min(.85 * width / (right - left), Math.max(1, height - 65) / (top - bottom));
    const x = (left + right) / 2, y = (top + bottom) / 2;
    const project = new DOMMatrix().scaleSelf(2 * zoom / width, 2 * zoom / height, -1).translateSelf(-x, -y);
    canvas.style.setProperty("--base", `${width / 2 - x * zoom}px ${height / 2 + y * zoom}px`);
    canvas.style.setProperty("--shadow", `${zoom * .12}px ${zoom * .027}px`);
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.uniformMatrix4fv(projection, false, project.toFloat32Array());
    for (const link of links) {
      gl.uniformMatrix4fv(matrix, false, link.pose.toFloat32Array());
      for (const {vao, count, servo} of link.parts) {
        gl.bindVertexArray(vao);
        if (servo) gl.uniform3f(color, .2, .23, .25);
        else if (highlightedJoints.includes(link.name)) gl.uniform3f(color, .05, .72, .60);
        else gl.uniform3f(color, 1., .75, .18);
        gl.drawElements(gl.TRIANGLES, count, gl.UNSIGNED_SHORT, 0);
      }
    }
  };
}

export function createArmView(canvas) {
  const hint = document.querySelector("#armHint");
  const home = [-25, 17];
  let [yaw, pitch] = home;
  let drag, joints, highlightedJoints, render;
  const redraw = () => render?.(joints, highlightedJoints, yaw, pitch);
  const gl = canvas.getContext("webgl2", {antialias:true, alpha:true});
  function unavailable() {
    hint.textContent = "3D unavailable. Check WebGL and reload.";
  }
  if (!gl) unavailable();
  else {
    fetch("/so101.glb").then(response => response.arrayBuffer()).then(bytes => {
      function init() {
        render = renderer(gl, bytes);
        hint.textContent = "Drag to rotate";
        redraw();
      }
      canvas.addEventListener("webglcontextlost", event => event.preventDefault());
      canvas.addEventListener("webglcontextrestored", init);
      init();
    }).catch(unavailable);
  }
  function rotate(horizontal, vertical) {
    yaw = horizontal;
    pitch = Math.max(-55, Math.min(75, vertical));
    redraw();
  }
  canvas.onpointerdown = event => {
    canvas.setPointerCapture(event.pointerId);
    drag = {x:event.clientX, y:event.clientY, yaw, pitch};
  };
  canvas.onpointermove = event => {
    if (!drag) return;
    rotate(drag.yaw + .5 * (event.clientX - drag.x), drag.pitch - .4 * (event.clientY - drag.y));
  };
  canvas.onlostpointercapture = () => { drag = null; };
  canvas.ondblclick = () => rotate(...home);
  canvas.onkeydown = event => {
    switch (event.key) {
      case "ArrowLeft": rotate(yaw - 10, pitch); break;
      case "ArrowRight": rotate(yaw + 10, pitch); break;
      case "ArrowUp": rotate(yaw, pitch + 10); break;
      case "ArrowDown": rotate(yaw, pitch - 10); break;
      case "Home": rotate(...home); break;
      default: return;
    }
    event.preventDefault();
  };
  return (current, highlight) => {
    joints = current;
    highlightedJoints = highlight;
    redraw();
  };
}
