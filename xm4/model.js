// SPDX-License-Identifier: AGPL-3.0-or-later
// A stylised WH-1000XM4, generated in code and drawn with plain WebGL.
"use strict";

window.HeadphoneModel = (() => {
  const TAU = Math.PI * 2;
  const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
  const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  const unit = (a) => { const l = Math.hypot(...a) || 1; return a.map((v) => v / l); };
  const range = (n, f) => Array.from({ length: n }, (_, i) => f(i));

  // Each part is a grid of points: rows along the shape, columns around it.
  function surface(rows, material, fallback) {
    const data = [];
    const R = rows.length, C = rows[0].length;
    const normals = rows.map((row, i) => row.map((_, j) => {
      const du = sub(row[(j + 1) % C], row[(j + C - 1) % C]);
      const dv = sub(rows[Math.min(i + 1, R - 1)][j], rows[Math.max(i - 1, 0)][j]);
      const n = cross(du, dv);
      return Math.hypot(...n) < 1e-7 ? fallback : unit(n);
    }));
    for (let i = 0; i < R - 1; i++) {
      for (let j = 0; j < C; j++) {
        const k = (j + 1) % C;
        for (const [a, b] of [[i, j], [i + 1, j], [i + 1, k], [i, j], [i + 1, k], [i, k]]) {
          data.push(...rows[a][b], ...normals[a][b]);
        }
      }
    }
    return { material, data: new Float32Array(data) };
  }

  // A tube along a path, with an elliptical cross-section.
  function tube(path, radii, material, sides = 28) {
    const rows = path.map((p, i) => {
      const t = unit(sub(path[Math.min(i + 1, path.length - 1)], path[Math.max(i - 1, 0)]));
      const depth = unit(sub([0, 0, 1], t.map((v) => v * t[2])));
      const out = unit(cross(t, depth));
      const [a, b] = radii(i / (path.length - 1));
      return range(sides, (j) => {
        const c = Math.cos(j / sides * TAU) * a, s = Math.sin(j / sides * TAU) * b;
        return p.map((v, k) => v + out[k] * c + depth[k] * s);
      });
    });
    return surface(rows, material, [0, 1, 0]);
  }

  // Oval outline of an ear cup, slightly squared off.
  const oval = (a, ry = 0.6, rz = 0.47) => {
    const c = Math.cos(a), s = Math.sin(a), p = 2 / 2.25;
    return [Math.sign(c) * Math.abs(c) ** p * ry, Math.sign(s) * Math.abs(s) ** p * rz];
  };

  // Places a point given relative to one ear cup. d points away from the head.
  const TILT = 0.09, CUP_X = 0.95, CUP_Y = -0.62;
  const onCup = (side, d, y, z) => [
    side * (CUP_X + d * Math.cos(TILT) + y * Math.sin(TILT)),
    CUP_Y - d * Math.sin(TILT) + y * Math.cos(TILT),
    z,
  ];

  // Lofts oval rings given as [depth, scale] pairs.
  const loft = (side, profile, material) => surface(
    profile.map(([d, k]) => range(64, (j) => {
      const [y, z] = oval(j / 64 * TAU);
      return onCup(side, d, y * k, z * k);
    })), material, [side, 0, 0]);

  function cup(side) {
    const parts = [
      // outer shell
      loft(side, [[-0.06, 0.9], [-0.04, 0.98], [0.02, 1], [0.12, 0.99], [0.19, 0.95],
        [0.235, 0.87], [0.262, 0.72], [0.278, 0.5], [0.288, 0.25], [0.291, 0]], "shell"),
      loft(side, [[-0.06, 0.9], [-0.09, 0.88]], "trim"),
      loft(side, [[-0.13, 0.62], [-0.115, 0.3], [-0.11, 0]], "fabric"),
    ];
    // ear cushion: a soft ring around the oval
    const rows = range(65, (i) => {
      const [y, z] = oval(i / 64 * TAU);
      return range(24, (j) => {
        const a = j / 24 * TAU, k = 0.76 + 0.2 * Math.cos(a);
        return onCup(side, -0.19 + 0.13 * Math.sin(a), y * k, z * k);
      });
    });
    parts.push(surface(rows, "cushion", [0, 1, 0]));
    // microphone openings with a copper rim
    for (const [y, z, r] of [[0.33, 0.12, 0.055], [-0.36, -0.1, 0.032]]) {
      const d = 0.272;
      const disc = (radius, depth) => range(24, (j) => onCup(side, depth,
        y + Math.cos(j / 24 * TAU) * radius, z + Math.sin(j / 24 * TAU) * radius));
      parts.push(surface([disc(r, d), disc(r * 0.9, d + 0.018)], "accent", [side, 0, 0]));
      parts.push(surface([disc(r * 0.9, d + 0.018), disc(0.001, d + 0.02)], "fabric", [side, 0, 0]));
    }
    return parts;
  }

  function yoke(side) {
    const curve = [[1.03, 0.42, 0], [1.1, 0.18, 0], [1.2, -0.1, 0], [1.24, -0.38, 0], [1.2, -0.58, 0]];
    const path = smooth(curve.map(([x, y, z]) => [side * x, y, z]), 8);
    return [
      tube(path, (t) => [0.04, 0.09 - 0.025 * t], "shell"),
      tube([[side * 1.02, 0.47, 0], [side * 1.07, 0.26, 0]], () => [0.075, 0.16], "trim"),
    ];
  }

  // Catmull-Rom spline through the given points.
  function smooth(points, steps) {
    const at = (i) => points[Math.max(0, Math.min(points.length - 1, i))];
    const out = [];
    for (let i = 0; i < points.length - 1; i++) {
      const [a, b, c, d] = [at(i - 1), at(i), at(i + 1), at(i + 2)];
      for (let s = 0; s < steps; s++) {
        const t = s / steps;
        out.push([0, 1, 2].map((k) => 0.5 * (2 * b[k] + (c[k] - a[k]) * t
          + (2 * a[k] - 5 * b[k] + 4 * c[k] - d[k]) * t * t
          + (3 * b[k] - a[k] - 3 * c[k] + d[k]) * t * t * t)));
      }
    }
    out.push(points[points.length - 1]);
    return out;
  }

  function build() {
    const arc = (from, to, rx, ry, n) => range(n + 1, (i) => {
      const a = from + (to - from) * i / n;
      return [rx * Math.cos(a), 0.42 + ry * Math.sin(a), 0];
    });
    const taper = (t) => Math.min(1, 0.45 + Math.sin(Math.PI * t) * 3);
    return [
      tube(arc(0, Math.PI, 1.03, 0.98, 80), (t) => [0.05, 0.14 + 0.03 * Math.sin(Math.PI * t)], "shell"),
      tube(arc(0.52, Math.PI - 0.52, 0.975, 0.925, 60),
        (t) => [0.065 * taper(t), 0.16 * taper(t)], "cushion"),
      ...[-1, 1].flatMap((side) => [...cup(side), ...yoke(side)]),
    ];
  }

  // colour, shininess, specular strength
  const FINISHES = {
    black: { shell: [0.105, 0.108, 0.118], trim: [0.06, 0.062, 0.068],
      cushion: [0.075, 0.075, 0.08], accent: [0.72, 0.52, 0.34] },
    silver: { shell: [0.74, 0.72, 0.68], trim: [0.55, 0.54, 0.51],
      cushion: [0.66, 0.64, 0.6], accent: [0.78, 0.6, 0.42] },
    blue: { shell: [0.12, 0.17, 0.29], trim: [0.08, 0.11, 0.2],
      cushion: [0.09, 0.12, 0.21], accent: [0.74, 0.55, 0.37] },
  };
  const GLOSS = { shell: [22, 0.2], trim: [40, 0.3], cushion: [6, 0.07],
    fabric: [4, 0.02], accent: [36, 0.8] };

  const VERTEX = `
    attribute vec3 position, normal;
    uniform mat3 turn;
    uniform vec2 scale;
    varying vec3 n, p;
    void main() {
      p = turn * (position - vec3(0.0, 0.1, 0.0));
      n = turn * normal;
      float w = 1.0 - p.z * 0.13;
      gl_Position = vec4(p.xy * scale, -p.z * 0.25, w);
    }`;
  const FRAGMENT = `
    precision mediump float;
    uniform vec3 colour;
    uniform vec2 gloss;
    varying vec3 n, p;
    void main() {
      vec3 view = normalize(vec3(0.0, 0.0, 6.0) - p);
      vec3 N = normalize(n);
      if (dot(N, view) < 0.0) N = -N;
      vec3 key = normalize(vec3(-0.5, 0.75, 0.65));
      vec3 fill = normalize(vec3(0.8, 0.1, 0.4));
      float light = 0.42 + 0.28 * N.y * 0.5 + 0.65 * max(dot(N, key), 0.0)
                  + 0.22 * max(dot(N, fill), 0.0);
      float spec = pow(max(dot(N, normalize(key + view)), 0.0), gloss.x) * gloss.y;
      float rim = pow(1.0 - max(dot(N, view), 0.0), 3.0) * 0.22;
      gl_FragColor = vec4(colour * light + spec + rim * vec3(0.55, 0.65, 0.9), 1.0);
    }`;

  function start(canvas) {
    const gl = canvas.getContext("webgl", { antialias: true });
    if (!gl) return null;
    const program = gl.createProgram();
    for (const [type, source] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]]) {
      const shader = gl.createShader(type);
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      gl.attachShader(program, shader);
    }
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return null;
    gl.useProgram(program);

    const parts = build().map(({ material, data }) => {
      const buffer = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
      gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
      return { material, buffer, count: data.length / 6 };
    });
    const position = gl.getAttribLocation(program, "position");
    const normal = gl.getAttribLocation(program, "normal");
    const uniform = (name) => gl.getUniformLocation(program, name);
    const U = { turn: uniform("turn"), scale: uniform("scale"),
      colour: uniform("colour"), gloss: uniform("gloss") };
    gl.enableVertexAttribArray(position);
    gl.enableVertexAttribArray(normal);
    gl.enable(gl.DEPTH_TEST);

    let finish = "black", yaw = -0.62, pitch = 0.16, drag = null, idleSince = 0;
    const still = matchMedia("(prefers-reduced-motion: reduce)");

    canvas.onpointerdown = (e) => { drag = [e.clientX, e.clientY]; canvas.setPointerCapture(e.pointerId); };
    canvas.onpointerup = canvas.onpointercancel = () => { drag = null; idleSince = performance.now(); };
    canvas.onpointermove = (e) => {
      if (!drag) return;
      yaw += (e.clientX - drag[0]) * 0.01;
      pitch = Math.max(-0.7, Math.min(0.9, pitch + (e.clientY - drag[1]) * 0.008));
      drag = [e.clientX, e.clientY];
    };

    function frame(now) {
      requestAnimationFrame(frame);
      const ratio = Math.min(devicePixelRatio || 1, 2);
      const w = Math.round(canvas.clientWidth * ratio), h = Math.round(canvas.clientHeight * ratio);
      if (!w || !h) return;
      if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
      // a gentle sway once the model is left alone
      const sway = still.matches || drag ? 0 : Math.sin(now / 2400) * 0.22 * Math.min(1, (now - idleSince) / 2000);
      const a = yaw + sway, ca = Math.cos(a), sa = Math.sin(a), cb = Math.cos(pitch), sb = Math.sin(pitch);
      gl.viewport(0, 0, w, h);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      gl.uniformMatrix3fv(U.turn, false, [ca, sb * sa, -cb * sa, 0, cb, sb, sa, -sb * ca, cb * ca]);
      const size = Math.min(w / 3.0, h / 3.1);
      gl.uniform2f(U.scale, 2 * size / w, 2 * size / h);
      for (const part of parts) {
        gl.bindBuffer(gl.ARRAY_BUFFER, part.buffer);
        gl.vertexAttribPointer(position, 3, gl.FLOAT, false, 24, 0);
        gl.vertexAttribPointer(normal, 3, gl.FLOAT, false, 24, 12);
        gl.uniform3fv(U.colour, FINISHES[finish][part.material] || [0.03, 0.03, 0.035]);
        gl.uniform2fv(U.gloss, GLOSS[part.material]);
        gl.drawArrays(gl.TRIANGLES, 0, part.count);
      }
    }
    requestAnimationFrame(frame);
    return { setFinish: (name) => { if (FINISHES[name]) finish = name; } };
  }

  return { start };
})();
