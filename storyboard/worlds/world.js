// world.js: builds a world from its data (a .json file in this folder, such as plain.json).
//
// A world is: ground (a height you can ask for at any spot), grass, a sky with what hangs in it, lights, and the
// places where everyone starts. Everything here is drawn by code with the three.js in vendor/: no model files, no
// pictures from the internet. A set made by an AI model (a 3D file) would be one more thing in the data; loading
// one is a later step.
//
// The page and the characters only use what build() gives back: scene, height(x, z), update(), setBodies().
import * as THREE from 'three';

export const rad = d => d * Math.PI / 180;

// a random-number maker that gives the same numbers every time for the same seed, so the world is the same each visit
export function rng(seed) {
  let a = (seed >>> 0) || 1;
  return () => {
    a = a + 0x6D2B79F5 | 0;
    let t = Math.imul(a ^ a >>> 15, 1 | a);
    t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t;
    return ((t ^ t >>> 14) >>> 0) / 4294967296;
  };
}

// A bearing is degrees clockwise from the first view (which looks along -z); height is degrees above the horizon.
export function skyDirection(bearingDeg, heightDeg = 0) {
  const b = rad(bearingDeg), e = rad(heightDeg);
  return new THREE.Vector3(Math.sin(b) * Math.cos(e), Math.sin(e), -Math.cos(b) * Math.cos(e));
}
// which way a character turned to a bearing faces (its own front is +z)
export const yawOfBearing = deg => Math.PI - rad(deg);

// a colour as the three numbers a canvas wants (0 to 255)
export function hexBytes(hex) {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex), n = m ? parseInt(m[1], 16) : 0xffffff;
  return [n >> 16 & 255, n >> 8 & 255, n & 255];
}

// ---------------------------------------------------------------- noise, for marbled paint

export function noise3(seed) {
  const r = rng(seed), perm = new Uint8Array(512), val = new Float32Array(256);
  for (let i = 0; i < 256; i++) { perm[i] = i; val[i] = r(); }
  for (let i = 255; i > 0; i--) { const j = Math.floor(r() * (i + 1)); const t = perm[i]; perm[i] = perm[j]; perm[j] = t; }
  for (let i = 0; i < 256; i++) perm[i + 256] = perm[i];
  const fade = t => t * t * (3 - 2 * t);
  return (x, y, z) => {
    const xf = Math.floor(x), yf = Math.floor(y), zf = Math.floor(z);
    const xi = xf & 255, yi = yf & 255, zi = zf & 255;
    const u = fade(x - xf), v = fade(y - yf), w = fade(z - zf);
    const a = perm[xi] + yi, b = perm[xi + 1] + yi;
    const aa = perm[a] + zi, ab = perm[a + 1] + zi, ba = perm[b] + zi, bb = perm[b + 1] + zi;
    const x1 = val[perm[aa]] + (val[perm[ba]] - val[perm[aa]]) * u;
    const x2 = val[perm[ab]] + (val[perm[bb]] - val[perm[ab]]) * u;
    const x3 = val[perm[aa + 1]] + (val[perm[ba + 1]] - val[perm[aa + 1]]) * u;
    const x4 = val[perm[ab + 1]] + (val[perm[bb + 1]] - val[perm[ab + 1]]) * u;
    const y1 = x1 + (x2 - x1) * v, y2 = x3 + (x4 - x3) * v;
    return y1 + (y2 - y1) * w;
  };
}

function fbm(n, x, y, z, octaves) {
  let amp = 0.5, f = 1, sum = 0, norm = 0;
  for (let i = 0; i < octaves; i++) { sum += amp * n(x * f, y * f, z * f); norm += amp; amp *= 0.5; f *= 2.03; }
  return sum / norm;
}

// Marbled poured paint wrapped around a ball: swirls of the given colours, with no seam and no pinched poles
// (the noise is asked for in 3D, on the ball's surface). bands > 1 pulls the swirls into bands around the middle.
export function marbleCanvas(colors, seed, width, height, { scale = 1.5, warp = 1.5, cycles = 2.3, bands = 1, speck = 0, sharp = 0.12, veins = 0.2 } = {}) {
  const n = noise3(seed), cols = colors.map(hexBytes), k = cols.length;
  const canvas = document.createElement('canvas');
  canvas.width = width; canvas.height = height;
  const ctx = canvas.getContext('2d'), img = ctx.createImageData(width, height), px = img.data;
  const r = rng(seed * 31 + 7);
  for (let j = 0; j < height; j++) {
    const th = Math.PI * (j + 0.5) / height, st = Math.sin(th), ct = Math.cos(th);
    for (let i = 0; i < width; i++) {
      const ph = 2 * Math.PI * (i + 0.5) / width;
      const x = -Math.cos(ph) * st * scale, y = ct * scale * bands, z = Math.sin(ph) * st * scale;
      const wx = fbm(n, x + 1.7, y + 9.2, z + 3.1, 3), wy = fbm(n, x + 8.3, y + 2.8, z + 5.5, 3), wz = fbm(n, x + 4.1, y + 6.6, z + 0.9, 3);
      const X = x + warp * (wx - 0.5) * 2, Y = y + warp * (wy - 0.5) * 2, Z = z + warp * (wz - 0.5) * 2;
      // the paint is stirred twice: the swirls are themselves swirled
      const sx = fbm(n, X * 1.2 + 5.2, Y * 1.2 + 1.3, Z * 1.2 + 2.8, 3), sy = fbm(n, X * 1.2 + 9.1, Y * 1.2 + 7.7, Z * 1.2 + 4.4, 3);
      const v = fbm(n, X + warp * 0.9 * (sx - 0.5) * 2, Y + warp * 0.9 * (sy - 0.5) * 2, Z + warp * 0.9 * (sx + sy - 1), 4);
      let t = (v * cycles + 0.3 * wx) * k;
      t -= Math.floor(t / k) * k;
      const i0 = Math.floor(t) % k, i1 = (i0 + 1) % k;
      let f = t - Math.floor(t);
      f = f < sharp ? 0 : f > 1 - sharp ? 1 : (f - sharp) / (1 - 2 * sharp);     // how wide the fields of one colour are
      f = f * f * (3 - 2 * f);
      const vein = Math.pow(1 - Math.abs(2 * ((v * cycles * 3.1) % 1) - 1), 7) * veins;   // thin threads of lighter paint
      const light = 0.88 + 0.24 * wz + vein, o = (j * width + i) * 4;
      for (let c = 0; c < 3; c++) px[o + c] = Math.min(255, (cols[i0][c] + (cols[i1][c] - cols[i0][c]) * f) * light);
      if (speck && r() < speck) { px[o] = px[o + 1] = px[o + 2] = 255; }
      px[o + 3] = 255;
    }
  }
  ctx.putImageData(img, 0, 0);
  return canvas;
}

export function canvasTexture(canvas, { repeat = false, color = true } = {}) {
  const t = new THREE.CanvasTexture(canvas);
  if (color) t.colorSpace = THREE.SRGBColorSpace;
  t.wrapS = THREE.RepeatWrapping;
  t.wrapT = repeat ? THREE.RepeatWrapping : THREE.ClampToEdgeWrapping;
  t.anisotropy = 4;
  return t;
}

// ---------------------------------------------------------------- the ground

export function heightFunction(ground) {
  const waves = ((ground && ground.waves) || []).slice(0, 6).map(([amp, length, deg, phase]) => {
    const k = 2 * Math.PI / length, r = rad(deg);
    return [amp, Math.cos(r) * k, Math.sin(r) * k, phase || 0];
  });
  const height = (x, z) => { let h = 0; for (const w of waves) h += w[0] * Math.sin(x * w[1] + z * w[2] + w[3]); return h; };
  height.waves = waves;
  return height;
}

const GROUND_GLSL = `
uniform vec4 uWaves[6];
float groundAt(vec2 p) {
  float h = 0.0;
  for (int i = 0; i < 6; i++) { vec4 w = uWaves[i]; h += w.x * sin(p.x * w.y + p.y * w.z + w.w); }
  return h;
}`;

const BODIES = 28;   // how many bodies can press the grass down and darken it at once

function groundTexture(colors, weights, seed) {
  // what the grass looks like from far off, where no single blades are drawn: thousands of short strokes of paint
  const size = 512, canvas = document.createElement('canvas');
  canvas.width = canvas.height = size;
  const ctx = canvas.getContext('2d'), r = rng(seed);
  ctx.fillStyle = '#0d0716';
  ctx.fillRect(0, 0, size, size);
  const total = weights.reduce((a, b) => a + b, 0);
  const pick = () => { let x = r() * total; for (let i = 0; i < colors.length; i++) { x -= weights[i]; if (x <= 0) return colors[i]; } return colors[0]; };
  ctx.lineCap = 'round';
  for (let i = 0; i < 15000; i++) {
    const x = r() * size, y = r() * size, a = r() * Math.PI, len = 4 + r() * 9;
    ctx.strokeStyle = pick();
    ctx.globalAlpha = 0.6 + r() * 0.4;
    ctx.lineWidth = 1 + r() * 1.6;
    for (const [ox, oy] of [[0, 0], [size, 0], [-size, 0], [0, size], [0, -size]]) {   // drawn again over the edges, so it tiles
      ctx.beginPath();
      ctx.moveTo(x + ox, y + oy);
      ctx.lineTo(x + ox + Math.cos(a) * len, y + oy + Math.sin(a) * len);
      ctx.stroke();
    }
  }
  const t = canvasTexture(canvas, { repeat: true });
  t.anisotropy = 8;
  return t;
}

function buildGround(data, height, shared) {
  const g = data.ground, R = g.radius || 64, seg = 220;
  const geo = new THREE.PlaneGeometry(2 * R, 2 * R, seg, seg);
  geo.rotateX(-Math.PI / 2);
  const pos = geo.attributes.position;
  for (let i = 0; i < pos.count; i++) pos.setY(i, height(pos.getX(i), pos.getZ(i)));
  pos.needsUpdate = true;
  geo.computeBoundingSphere();
  const mat = new THREE.ShaderMaterial({
    uniforms: { ...shared, uMap: { value: groundTexture(data.grass.colors, data.grass.weights || data.grass.colors.map(() => 1), (data.seed || 1) + 100) },
                uBase: { value: new THREE.Color(g.color || '#120a1e') } },
    vertexShader: `
      varying vec3 vW;
      void main() { vW = (modelMatrix * vec4(position, 1.0)).xyz; gl_Position = projectionMatrix * viewMatrix * vec4(vW, 1.0); }`,
    fragmentShader: `
      uniform sampler2D uMap; uniform vec3 uBase; uniform vec3 uCam; uniform vec2 uSoft; uniform vec3 uHaze; uniform vec3 uHazeAt; uniform float uBlades;
      uniform vec4 uBodies[${BODIES}]; uniform int uBodyCount;
      varying vec3 vW;
      void main() {
        float d = distance(vW, uCam);
        // what the grass looks like from far off: fine strokes of its colours in big soft patches (the same strokes,
        // blurred), and paler and warmer toward the horizon, where the light of the planet lies on it
        vec3 fine = texture2D(uMap, vW.xz * 0.31).rgb, soft = texture2D(uMap, vW.zx * 0.043 + 0.37, 4.0).rgb;
        vec3 far = fine * (0.6 + 1.4 * soft);
        far = mix(far, uHaze, smoothstep(uHazeAt.x, uHazeAt.y, d) * uHazeAt.z);
        // under the blades the ground is dark; where the blades thin out, it carries their colours on
        vec3 c = mix(uBase + far * 0.3, far * 0.75, smoothstep(uBlades * 0.34, uBlades * 0.5, d));
        float shade = 1.0;
        for (int i = 0; i < ${BODIES}; i++) {
          if (i >= uBodyCount) break;
          vec4 b = uBodies[i];
          float up = b.y - vW.y;
          shade *= 1.0 - 0.7 * (1.0 - smoothstep(b.w * 0.4, b.w * 1.7, distance(vW.xz, b.xz))) * (1.0 - smoothstep(0.0, 2.0, up));
        }
        c *= shade * (1.0 - smoothstep(uBlades * 0.33, uBlades * 0.45, d));      // dark where the last blades end, far from the camera
        c *= 1.0 - smoothstep(uSoft.x * 0.7, uSoft.x * 1.1, length(vW.xz));     // dark before the last blades end: no bare ground at the edge
        gl_FragColor = vec4(c, 1.0);
        #include <colorspace_fragment>
      }`,
  });
  const mesh = new THREE.Mesh(geo, mat);
  mesh.name = 'ground';
  return mesh;
}

// ---------------------------------------------------------------- the grass: ribbons of paint

function bladeGeometry(rows = 4) {
  // one ribbon standing at the origin: x is -1 or 1 (which edge), y runs 0 at the root to 1 at the tip
  const pos = [], idx = [];
  for (let i = 0; i < rows; i++) { const t = i / (rows - 1); pos.push(-1, t, 0, 1, t, 0); }
  for (let i = 0; i < rows - 1; i++) { const a = i * 2; idx.push(a, a + 1, a + 2, a + 1, a + 3, a + 2); }
  const g = new THREE.InstancedBufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  g.setIndex(idx);
  return g;
}

function buildGrass(layer, data, shared, seed) {
  const r = rng(seed), n = layer.blades, side = layer.side;
  const colors = data.grass.colors, weights = data.grass.weights || colors.map(() => 1), total = weights.reduce((a, b) => a + b, 0);
  const A = new Float32Array(n * 4), B = new Float32Array(n * 4);
  for (let i = 0; i < n; i++) {
    let pick = r() * total, c = 0;
    for (; c < colors.length - 1; c++) { pick -= weights[c]; if (pick <= 0) break; }
    const tall = r();
    A.set([r() * side, r() * side, layer.height[0] + (layer.height[1] - layer.height[0]) * tall * tall, r() * Math.PI * 2], i * 4);
    B.set([-0.25 + r() * 1.05, r() * 6.283, c, 0.7 + r() * 0.7], i * 4);
  }
  const geo = bladeGeometry(layer.rows || 5);
  geo.setAttribute('aA', new THREE.InstancedBufferAttribute(A, 4));
  geo.setAttribute('aB', new THREE.InstancedBufferAttribute(B, 4));
  geo.instanceCount = n;
  const mat = new THREE.ShaderMaterial({
    side: THREE.DoubleSide,
    uniforms: { ...shared, uSide: { value: side }, uWidth: { value: layer.width }, uFrom: { value: layer.from || 0 },
                uLean: { value: new THREE.Vector2(...(data.grass.lean || [0, 0])) }, uLast: { value: layer.last ? 1 : 0 },
                ...(layer.from ? { uBodyCount: { value: 0 } } : {}),      // far blades are not pressed down by anybody
                uColors: { value: Array.from({ length: 8 }, (_, i) => new THREE.Color(colors[i % colors.length])) } },
    vertexShader: `
      attribute vec4 aA; attribute vec4 aB;
      uniform vec3 uCam; uniform float uSide; uniform float uWidth; uniform float uFrom; uniform float uTime; uniform vec2 uSoft; uniform vec3 uHaze; uniform vec3 uHazeAt;
      uniform vec2 uLean; uniform float uLast; uniform vec3 uColors[8]; uniform vec4 uBodies[${BODIES}]; uniform int uBodyCount;
      ${GROUND_GLSL}
      varying vec3 vColor; varying float vEdge;
      void main() {
        // the patch of grass goes with the camera: a blade that falls off one side comes back in on the other
        vec2 rel = mod(aA.xy - uCam.xz + 0.5 * uSide, uSide) - 0.5 * uSide;
        vec2 w = uCam.xz + rel;
        float d = length(rel);
        float grow = (1.0 - smoothstep(0.36 * uSide, 0.5 * uSide, d)) * (1.0 - smoothstep(uSoft.x, uSoft.y, length(w)));
        grow *= 0.25 + 0.75 * smoothstep(0.15, 0.8, d);          // short right under the camera, so none stands in the lens
        if (uFrom > 0.0) grow *= smoothstep(uFrom * 0.5, uFrom, d);   // the big far blades do not grow near the camera
        float g = groundAt(w);
        vec2 dir = normalize(vec2(cos(aA.w), sin(aA.w)) + uLean);     // every blade leans its own way, and all of them a little the same way
        vec2 toCam = normalize(rel + vec2(0.0001));
        vec2 across = normalize(mix(vec2(-dir.y, dir.x), vec2(-toCam.y, toCam.x), 0.55));   // turned partly to face the camera
        float t = position.y, edge = position.x;
        float sway = sin(uTime * 1.25 + aB.y + w.x * 0.33 + w.y * 0.21) * 0.09 + sin(uTime * 3.1 + aB.y * 1.7) * 0.025;
        float bend = aB.x + sway;
        vec2 push = vec2(0.0);
        float press = 0.0, shade = 1.0;
        for (int i = 0; i < ${BODIES}; i++) {
          if (i >= uBodyCount) break;
          vec4 b = uBodies[i];
          vec2 dv = w - b.xz;
          float dd = length(dv), up = b.y - g;
          float k = (1.0 - smoothstep(b.w * 0.5 + 0.08, b.w * 1.45 + 0.24, dd)) * (1.0 - smoothstep(0.02, 0.45, up));
          push += dv / max(dd, 0.001) * k;
          press = max(press, k);
          shade *= 1.0 - 0.62 * (1.0 - smoothstep(b.w * 0.55, b.w * 2.0, dd)) * (1.0 - smoothstep(0.0, 1.8, up));
        }
        float h = aA.z * grow * (1.0 - 0.8 * press);
        h *= mix(0.25, 1.0, smoothstep(0.45, 1.8, length(w - uCam.xz)));          // no blade stands right in front of the lens
        float c = t * t;
        vec3 p = vec3(w.x, g + h * t * (1.0 - 0.2 * bend * bend), w.y);
        p.xz += across * edge * aB.w * uWidth * (1.0 - pow(t, 1.8)) * (0.4 + 0.6 * grow) + dir * (bend * h * c) + push * (h * c * 1.1 + 0.03 * t);
        float lit = mix(0.07, 1.12, pow(t, 0.9)) * mix(0.78, 1.15, fract(aB.y * 7.31));
        float haze = smoothstep(uHazeAt.x, uHazeAt.y, distance(p, uCam)) * uHazeAt.z;
        vColor = mix(uColors[int(aB.z + 0.5)] * lit, uHaze * (0.4 + 0.6 * t), haze) * shade;
        vColor *= 1.0 - uLast * smoothstep(0.34 * uSide, 0.47 * uSide, d);     // the furthest blades go dark before they end
        vEdge = edge;
        gl_Position = projectionMatrix * viewMatrix * vec4(p, 1.0);
      }`,
    fragmentShader: `
      varying vec3 vColor; varying float vEdge;
      void main() {
        float ridge = 1.0 - abs(vEdge);                     // lighter down the middle, like a ribbon of wet paint
        gl_FragColor = vec4(vColor * (0.66 + 0.5 * ridge * ridge), 1.0);
        #include <colorspace_fragment>
      }`,
  });
  const mesh = new THREE.Mesh(geo, mat);
  mesh.frustumCulled = false;   // the blades are placed by the shader, so three.js cannot know where they are
  mesh.name = 'grass';
  mesh.userData.blades = n;
  return mesh;
}

// ---------------------------------------------------------------- the sky

function buildStars(stars, seed) {
  const r = rng(seed), n = stars.count || 2000;
  const pos = new Float32Array(n * 3), col = new Float32Array(n * 3), size = new Float32Array(n);
  const colors = (stars.colors || ['#ffffff']).map(c => new THREE.Color(c));
  const [s0, s1] = stars.size || [1, 3];
  for (let i = 0; i < n; i++) {
    const y = -0.03 + r() * 1.03, a = r() * Math.PI * 2, k = Math.sqrt(Math.max(0, 1 - y * y));   // the whole sky above the horizon
    pos.set([Math.cos(a) * k * 900, y * 900, Math.sin(a) * k * 900], i * 3);
    const c = colors[Math.floor(r() * colors.length)], bright = 0.35 + 0.65 * r();
    col.set([c.r * bright, c.g * bright, c.b * bright], i * 3);
    const big = r();
    size[i] = s0 + (s1 - s0) * big * big * big;    // most are specks, a few are blobs
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  geo.setAttribute('aColor', new THREE.BufferAttribute(col, 3));
  geo.setAttribute('aSize', new THREE.BufferAttribute(size, 1));
  const mat = new THREE.ShaderMaterial({
    uniforms: { uPixels: { value: 1 } },
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
    vertexShader: `
      attribute vec3 aColor; attribute float aSize; uniform float uPixels; varying vec3 vC;
      void main() { vC = aColor; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); gl_PointSize = aSize * uPixels; }`,
    fragmentShader: `
      varying vec3 vC;
      void main() {
        float a = 1.0 - smoothstep(0.25, 0.5, length(gl_PointCoord - 0.5));
        gl_FragColor = vec4(vC * a, 1.0);
        #include <colorspace_fragment>
      }`,
  });
  const points = new THREE.Points(geo, mat);
  points.frustumCulled = false;
  return points;
}

function glowTexture() {
  const c = document.createElement('canvas');
  c.width = c.height = 256;
  const ctx = c.getContext('2d'), g = ctx.createRadialGradient(128, 128, 0, 128, 128, 128);
  g.addColorStop(0, 'rgba(255,255,255,1)');
  g.addColorStop(0.32, 'rgba(255,255,255,0.75)');
  g.addColorStop(0.5, 'rgba(255,255,255,0.22)');
  g.addColorStop(1, 'rgba(255,255,255,0)');
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, 256, 256);
  return canvasTexture(c);
}

function buildPlanet(planet) {
  const group = new THREE.Group(), far = 600;
  const dir = skyDirection(planet.bearing || 0, planet.height || 0);
  const radius = far * Math.tan(rad((planet.size || 30) / 2));
  const map = canvasTexture(marbleCanvas(planet.colors, planet.seed || 1, 1024, 512, { scale: 1.5, warp: 1.3, cycles: 2.0, bands: 2.2, sharp: 0.03, veins: 0.16 }));
  const glow = new THREE.Color(planet.glow || '#ff6a2a');
  const ball = new THREE.Mesh(new THREE.SphereGeometry(radius, 64, 40), new THREE.ShaderMaterial({
    uniforms: { uMap: { value: map }, uGlow: { value: glow }, uRim: { value: new THREE.Color(planet.rim || '#e0407a') } },
    vertexShader: `
      varying vec2 vUv; varying vec3 vN;
      void main() { vUv = uv; vN = normalize(normalMatrix * normal); gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`,
    fragmentShader: `
      uniform sampler2D uMap; uniform vec3 uGlow; uniform vec3 uRim; varying vec2 vUv; varying vec3 vN;
      void main() {
        vec3 c = texture2D(uMap, vUv).rgb;
        float f = clamp(vN.z, 0.0, 1.0);                       // 1 where the ball faces us, 0 at its edge
        c = mix(c, uRim, pow(1.0 - f, 1.7) * 0.7) * (0.84 + 0.2 * f) + uGlow * pow(1.0 - f, 4.0) * 0.25;
        gl_FragColor = vec4(c, 1.0);
        #include <colorspace_fragment>
      }`,
  }));
  ball.position.copy(dir).multiplyScalar(far);
  ball.rotation.set(0.25, 1.1, 0.18);
  const halo = new THREE.Sprite(new THREE.SpriteMaterial({ map: glowTexture(), color: glow, blending: THREE.AdditiveBlending,
    transparent: true, depthWrite: false, fog: false, opacity: 0.5 }));
  halo.position.copy(dir).multiplyScalar(far + 40);
  halo.scale.setScalar(radius * 3.3);
  group.add(halo, ball);
  group.userData = { ball, dir, radius, far, map };
  return group;
}

// ---------------------------------------------------------------- the floating globes that drip

function dripGeometry(length, thick) {
  // a strand of paint running down to a drop: wide where it leaves the globe, thin, then a round bead at the end
  const pts = [], bead = thick * 1.25, n = 14;
  for (let i = 0; i <= n; i++) {
    const t = i / n, y = -t * length;
    const strand = thick * (0.32 + 0.9 * Math.pow(1 - t, 2.2));
    const drop = bead * Math.sqrt(Math.max(0, 1 - Math.pow((t - 0.9) / 0.1, 2)));
    pts.push(new THREE.Vector2(Math.max(t >= 1 ? 0 : strand * (t > 0.92 ? 0.6 : 1), t > 0.8 ? drop : 0), y));
  }
  pts.push(new THREE.Vector2(0, -length - 0.001));
  return new THREE.LatheGeometry(pts, 10);
}

function buildGlobe(g) {
  const r = rng((g.seed || 1) * 97), group = new THREE.Group();
  const map = canvasTexture(marbleCanvas(g.colors, g.seed || 1, 384, 192, { scale: 1.5, warp: 1.5, cycles: 1.6, speck: 0.0012, sharp: 0.08, veins: 0.25 }));
  const ball = new THREE.Mesh(new THREE.SphereGeometry(g.radius, 48, 32), new THREE.MeshPhysicalMaterial({
    map, emissive: 0xffffff, emissiveMap: map, emissiveIntensity: 0.42, roughness: 0.28, clearcoat: 1, clearcoatRoughness: 0.08, fog: false }));
  ball.rotation.set(r() * 3, r() * 6, r() * 3);
  group.add(ball);
  const drips = new THREE.Group();
  for (let i = 0; i < (g.drips || 0); i++) {
    // where it leaves the globe: on the lower half, more of them near the rim that faces the first view
    const a = r() * Math.PI * 2, down = 0.25 + r() * 0.75, k = Math.sqrt(1 - down * down);
    const length = g.radius * (0.25 + r() * r() * 1.5), thick = g.radius * (0.035 + r() * 0.04);
    const color = new THREE.Color(g.colors[Math.floor(r() * g.colors.length)]);
    const drip = new THREE.Mesh(dripGeometry(length, thick), new THREE.MeshPhysicalMaterial({
      color, emissive: color, emissiveIntensity: 0.38, roughness: 0.25, clearcoat: 1, clearcoatRoughness: 0.1, fog: false }));
    drip.position.set(Math.cos(a) * k * g.radius * 0.97, -down * g.radius * 0.97, Math.sin(a) * k * g.radius * 0.97);
    drip.userData = { phase: r() * 6.28, length };
    drips.add(drip);
  }
  group.add(drips);
  group.position.set(g.at[0], g.at[1], g.at[2]);
  group.userData = { ball, drips, home: g.at.slice(), phase: r() * 6.28, radius: g.radius };
  return group;
}

// ---------------------------------------------------------------- light: what shines on the glossy paint

function buildReflections(renderer, data) {
  // a tiny stand-in scene, photographed all around once: the planet, a soft studio light, the globes and the
  // glowing grass. Glossy things in the world mirror it.
  const env = new THREE.Scene();
  env.background = new THREE.Color(0x0d0818);
  const glowing = (geo, color, power) => new THREE.Mesh(geo, new THREE.MeshBasicMaterial({ color: new THREE.Color(color).multiplyScalar(power), side: THREE.DoubleSide }));
  const planet = data.sky.planet;
  if (planet) {
    const m = glowing(new THREE.SphereGeometry(30 * Math.tan(rad(planet.size / 2)), 24, 16), planet.glow || '#ff6a2a', 5);
    m.position.copy(skyDirection(planet.bearing, planet.height)).multiplyScalar(30);
    env.add(m);
  }
  const key = data.light.key;
  const box = glowing(new THREE.PlaneGeometry(24, 15), key.color, 8);
  box.position.copy(skyDirection(key.bearing, key.height)).multiplyScalar(22);
  box.lookAt(0, 0, 0);
  env.add(box);
  const fill = glowing(new THREE.PlaneGeometry(20, 12), '#8f9cff', 2.6);
  fill.position.copy(skyDirection(key.bearing + 150, 30)).multiplyScalar(24);
  fill.lookAt(0, 0, 0);
  env.add(fill);
  for (const g of data.globes || []) {
    const m = glowing(new THREE.SphereGeometry(g.radius * 0.5, 12, 8), g.colors[0], 3);
    m.position.set(g.at[0], g.at[1], g.at[2]).multiplyScalar(0.6);
    env.add(m);
  }
  const colors = data.grass.colors;
  for (let i = 0; i < 16; i++) {       // the grass all around, as patches of its colours low down
    const a = i / 16 * Math.PI * 2, m = glowing(new THREE.PlaneGeometry(9, 7), colors[i % colors.length], 1.5);
    m.position.set(Math.cos(a) * 18, -4.5, Math.sin(a) * 18);
    m.lookAt(0, 2, 0);
    env.add(m);
  }
  const pm = new THREE.PMREMGenerator(renderer);
  const target = pm.fromScene(env, 0.035);
  pm.dispose();
  env.traverse(o => { if (o.isMesh) { o.geometry.dispose(); o.material.dispose(); } });
  return target;
}

// ---------------------------------------------------------------- the whole world

export function build(data, renderer) {
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(data.sky.color || '#000000');
  scene.fog = new THREE.Fog(data.fog.color || '#000000', data.fog.from, data.fog.to);
  const height = heightFunction(data.ground), haze = data.haze || {};
  const waves = Array.from({ length: 6 }, (_, i) => new THREE.Vector4(...(height.waves[i] || [0, 0, 0, 0])));
  const bodies = Array.from({ length: BODIES }, () => new THREE.Vector4(0, -100, 0, 0.1));
  const shared = {     // the same numbers for the ground and both layers of grass
    uCam: { value: new THREE.Vector3() }, uTime: { value: 0 }, uWaves: { value: waves },
    uSoft: { value: new THREE.Vector2(data.ground.soft_from, data.ground.soft_to) },
    uHaze: { value: new THREE.Color(haze.color || '#ff9080') },
    uHazeAt: { value: new THREE.Vector3(haze.from || 12, haze.to || 70, haze.strength === undefined ? 0.5 : haze.strength) },
    uBodies: { value: bodies }, uBodyCount: { value: 0 }, uBlades: { value: data.grass.layers[data.grass.layers.length - 1].side },
  };
  const ground = buildGround(data, height, shared);
  // the grass is drawn in layers round the camera: fine and thick close by, fewer and bigger blades further off
  const grass = data.grass.layers.map((layer, i, all) => buildGrass({ ...layer, last: i === all.length - 1 }, data, shared, (data.seed || 1) + 1 + i * 7));
  scene.add(ground, ...grass);

  // what is too far to ever reach goes with the camera: the stars, the planet, and the dark below the horizon
  const sky = new THREE.Group();
  const stars = buildStars(data.sky.stars || {}, (data.seed || 1) + 3);
  const planet = data.sky.planet ? buildPlanet(data.sky.planet) : null;
  const below = new THREE.Mesh(new THREE.CircleGeometry(1000, 48), new THREE.MeshBasicMaterial({ color: 0x000000, fog: false }));
  below.rotation.x = -Math.PI / 2;
  sky.add(stars);
  if (planet) sky.add(planet);
  scene.add(sky, below);

  const globes = (data.globes || []).map(buildGlobe);
  scene.add(...globes);

  const L = data.light, key = new THREE.DirectionalLight(L.key.color, L.key.strength), rim = new THREE.DirectionalLight(L.rim.color, L.rim.strength);
  key.position.copy(skyDirection(L.key.bearing, L.key.height)).multiplyScalar(30);
  rim.position.copy(skyDirection(L.rim.bearing, L.rim.height)).multiplyScalar(30);
  scene.add(key, rim, new THREE.HemisphereLight(L.sky.above, L.sky.below, L.sky.strength));
  // A film lights the side of a face the camera sees. So one soft light travels with the camera and shines where it
  // looks, full when the key light is behind what is looked at and off when the key already lights it from the front.
  const fill = L.fill ? new THREE.DirectionalLight(L.fill.color, 0) : null;
  const keyFrom = key.position.clone().normalize(), ahead = new THREE.Vector3();
  if (fill) scene.add(fill, fill.target);
  const reflections = buildReflections(renderer, data);
  scene.environment = reflections.texture;

  let lowest = 0;
  for (const w of height.waves) lowest -= Math.abs(w[0]);
  const world = {
    data, scene, height, globes, grass,
    blades: grass.reduce((n, m) => n + m.userData.blades, 0),
    // how the ground slopes at a spot: the upward direction there
    normal(x, z, out = new THREE.Vector3()) {
      const e = 0.2;
      return out.set(height(x - e, z) - height(x + e, z), 2 * e, height(x, z - e) - height(x, z + e)).normalize();
    },
    // which bodies press the grass down and darken it: [{x, y, z, r}], the nearest to the camera first when there are many
    setBodies(list) {
      const n = Math.min(list.length, BODIES);
      for (let i = 0; i < n; i++) bodies[i].set(list[i].x, list[i].y, list[i].z, list[i].r);
      shared.uBodyCount.value = n;
    },
    // draw this share of the blades (1 is all of them), for a computer that is busy with something else
    setGrass(share) {
      for (const m of grass) m.geometry.instanceCount = Math.max(1000, Math.round(m.userData.blades * share));
    },
    update(time, camera, pixels) {
      shared.uCam.value.copy(camera.position);
      shared.uTime.value = time;
      stars.material.uniforms.uPixels.value = pixels;
      sky.position.copy(camera.position);
      below.position.set(camera.position.x, lowest - 2.5, camera.position.z);
      if (fill) {
        camera.getWorldDirection(ahead);
        fill.intensity = L.fill.strength * (1 - Math.max(0, -ahead.dot(keyFrom)));
        fill.position.copy(camera.position);
        fill.position.y += L.fill.lift ?? 1.2;
        fill.target.position.copy(camera.position).addScaledVector(ahead, 6);
      }
      for (const g of globes) {
        const u = g.userData;
        g.position.y = u.home[1] + Math.sin(time * 0.35 + u.phase) * 0.3;
        u.ball.rotation.y += 0.0009;
        for (const d of u.drips.children) d.scale.y = 1 + 0.06 * Math.sin(time * 0.8 + d.userData.phase);
      }
    },
    dispose() {
      reflections.dispose();
      scene.traverse(o => {
        if (o.geometry) o.geometry.dispose();
        for (const m of [].concat(o.material || [])) { for (const v of Object.values(m)) if (v && v.isTexture) v.dispose(); m.dispose(); }
      });
    },
  };
  return world;
}
