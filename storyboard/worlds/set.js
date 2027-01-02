// set.js: opens a world made from a movie's own picture (worlds.py keeps them, world_maker.py makes them).
//
// Such a world, a "set", is two pictures of everything that can be seen from one spot, the spot where the film's camera
// stood, all the way round it: one says what colour each direction has, the other how far away the thing in that
// direction is. From that spot it is the place itself. From anywhere else there is nothing to show, because nobody knows
// what is behind things. So in a set the camera stands still and turns (play.js), and what walks about in it is the cast.
//
// buildSet() gives back the same things as world.js's build() does (scene, height, setBodies, update, ...) and more:
//   stand     where the camera stands and how the film's camera looked: {eye, lens, tilt, turn, shape}
//   limit(b)  keeps a body where there is ground to stand on, and out from under the camera
//   spot()    the best place to stand for a wish
//
// Sizes: a picture does not say how big anything in it is. Distances are kept in heights of the film's camera above the
// ground, and the data says how many metres that is here (ground.eye).
import * as THREE from 'three';
import { rad, skyDirection } from './world.js';

const clamp = (v, a, b) => v < a ? a : v > b ? b : v;
const BODIES = 28;         // how many bodies can throw their shade on the set at once
const REACH = 40;          // how far out the ground is known, in camera heights
const NEAREST = 1.5;       // nobody comes nearer to the camera's spot than this, in camera heights (and see `nearest` below)

// ---------------------------------------------------------------- the two pictures

// How far away everything is: one number for each dot of a picture that goes all the way round (its middle straight ahead,
// the sky at the top), kept as nearness, one camera height divided by the distance, because that runs straight
// along flat ground. Two bytes a dot, the low one first; 65535 means `most`.
export async function readNearness(url, [W, H], most) {
  const res = await fetch(url, { cache: 'no-cache' });      // (asked again each time: a lifted character changes it)
  if (!res.ok) throw new Error('A file of this world is missing.');
  const buf = await res.arrayBuffer();
  if (buf.byteLength !== W * H * 2) throw new Error('A file of this world did not arrive whole.');
  const raw = new DataView(buf), near = new Float32Array(W * H);
  for (let i = 0; i < near.length; i++) near[i] = raw.getUint16(i * 2, true) * most / 65535;
  return near;
}

async function openPicture(blob, most) {
  const how = { premultiplyAlpha: 'none', colorSpaceConversion: 'none' };
  const bitmap = await createImageBitmap(blob, how);
  if (bitmap.width <= most) return bitmap;
  // this computer's graphics chip cannot hold a picture that wide
  const small = await createImageBitmap(bitmap, { ...how, resizeWidth: most, resizeHeight: Math.round(bitmap.height * most / bitmap.width), resizeQuality: 'high' });
  bitmap.close();
  return small;
}

// ---------------------------------------------------------------- the ground, read off the set

// The ground, in squares a third of a camera height wide. For each square:
//   height   the lowest thing the set shows there, smoothed (not across steps, so a boat does not make a hill round it)
//   walls    a square in which something stands that is as high as the cast or higher: a boat's side, a wall of a room,
//            a cliff. Nobody walks through those. What only hangs in the air above a square is no wall
//   the rest is ground nobody saw, because something nearer is in front of it. Its height is carried on from around it and
//            it may be walked on: whoever is there is behind that thing, and comes out again on its other side
class Ground {
  constructor(near, W, H, eye) {
    const cell = this.cell = eye / 3, n = this.n = 2 * Math.round(REACH * 3) + 1, half = this.half = (n - 1) / 2, TOP = 2.5 * eye;
    const low = new Float32Array(n * n).fill(Infinity), slices = new Uint8Array(n * n), turnX = new Float32Array(W), turnZ = new Float32Array(W);
    for (let i = 0; i < W; i++) { const b = ((i + 0.5) / W - 0.5) * 2 * Math.PI; turnX[i] = Math.sin(b); turnZ[i] = -Math.cos(b); }
    const dots = see => {                                           // every dot of the set that is not too high up or too far away
      for (let j = 1; j < H - 1; j++) {
        const e = (0.5 - (j + 0.5) / H) * Math.PI, level = Math.cos(e) * eye, up = Math.sin(e) * eye;
        for (let i = 0; i < W; i++) {
          const k = j * W + i, q = near[k], y = eye + up / q;
          if (!(Math.abs(y) <= 2 * TOP)) continue;
          // the rim of a thing, where its distance runs over into that of what is behind it, is neither of the two
          const a = near[i ? k - 1 : k + W - 1], b = near[i < W - 1 ? k + 1 : k - W + 1], c = near[k - W], d = near[k + W];
          if (Math.max(q, a, b, c, d) - Math.min(q, a, b, c, d) > 0.04) continue;
          const cx = Math.round(turnX[i] * level / q / cell) + half, cz = Math.round(turnZ[i] * level / q / cell) + half;
          if (cx >= 0 && cz >= 0 && cx < n && cz < n) see(cz * n + cx, y);
        }
      }
    };
    dots((o, y) => { if (y < low[o]) low[o] = y; });
    dots((o, y) => { const s = Math.floor((y - low[o]) / (0.13 * eye)); if (s < 6) slices[o] |= 1 << s; });
    const bits = v => { let c = 0; for (; v; v &= v - 1) c++; return c; };
    let h = Float32Array.from(low, y => y <= TOP ? y : NaN);
    this.seen = Uint8Array.from(h, v => v === v ? 1 : 0);          // squares in which a spot of the ground really lies
    const wall = Uint8Array.from(low, (y, o) => y < Infinity && (y > TOP || bits(slices[o]) >= 5) ? 1 : 0);
    // fill what nobody saw from around it, the nearest first
    for (let pass = 0; pass < n; pass++) {
      const g = h.slice();
      let grew = 0;
      for (let z = 0; z < n; z++) for (let x = 0; x < n; x++) {
        const k = z * n + x;
        if (h[k] === h[k]) continue;
        let sum = 0, m = 0;
        if (x > 0 && h[k - 1] === h[k - 1]) { sum += h[k - 1]; m++; }
        if (x < n - 1 && h[k + 1] === h[k + 1]) { sum += h[k + 1]; m++; }
        if (z > 0 && h[k - n] === h[k - n]) { sum += h[k - n]; m++; }
        if (z < n - 1 && h[k + n] === h[k + n]) { sum += h[k + n]; m++; }
        if (m) { g[k] = sum / m; grew++; }
      }
      h = g;
      if (!grew) break;
    }
    for (let pass = 0; pass < 4; pass++) {
      const g = h.slice();
      for (let z = 1; z < n - 1; z++) for (let x = 1; x < n - 1; x++) {
        const k = z * n + x;
        let sum = 0, m = 0;
        for (let dz = -n; dz <= n; dz += n) for (let dx = -1; dx <= 1; dx++) { const v = h[k + dz + dx]; if (Math.abs(v - h[k]) < 0.35 * eye) { sum += v; m++; } }
        g[k] = sum / m;
      }
      h = g;
    }
    this.filled = h.map(v => v === v ? v : 0);
    // how far out from the walls somebody is: 1 well clear of them, 0 well inside, and smooth in between, so a wall is a
    // line to go along and not a staircase of squares
    let free = Float32Array.from(wall, v => 1 - v);
    for (let pass = 0; pass < 2; pass++) {
      const g = free.slice();
      for (let z = 1; z < n - 1; z++) for (let x = 1; x < n - 1; x++) {
        const k = z * n + x;
        let sum = 0;
        for (let dz = -n; dz <= n; dz += n) sum += free[k + dz - 1] + free[k + dz] + free[k + dz + 1];
        g[k] = sum / 9;
      }
      free = g;
    }
    this.free = free;
    this.wall = wall;
  }
  read(map, x, z) {
    const n = this.n, fx = x / this.cell + this.half, fz = z / this.cell + this.half;
    const x0 = clamp(Math.floor(fx), 0, n - 2), z0 = clamp(Math.floor(fz), 0, n - 2), tx = clamp(fx - x0, 0, 1), tz = clamp(fz - z0, 0, 1), k = z0 * n + x0;
    return (map[k] * (1 - tx) + map[k + 1] * tx) * (1 - tz) + (map[k + n] * (1 - tx) + map[k + n + 1] * tx) * tz;
  }
  height(x, z) { return this.read(this.filled, x, z); }
  wasSeen(x, z) {
    const cx = Math.round(x / this.cell) + this.half, cz = Math.round(z / this.cell) + this.half;
    return cx >= 0 && cz >= 0 && cx < this.n && cz < this.n && this.seen[cz * this.n + cx] === 1;
  }
}

// ---------------------------------------------------------------- how it is drawn

// The set is drawn on the inside of a ball round the camera's spot. Every dot of the screen looks in some direction: what
// lies there has its colour in the one picture and its distance in the other. So the first view is the film's picture
// itself, as sharp as it is, and whoever stands behind a stone is cut off along the stone's own edge.
//
// The set carries its light in its picture, so no lamps shine on it. Only the cast darkens it: a soft shade under
// everyone, drawn out a little on the side away from the light.
function setMaterial(uniforms) {
  return new THREE.ShaderMaterial({
    side: THREE.BackSide, uniforms,
    vertexShader: `
      varying vec3 vTo;
      void main() { vTo = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`,
    fragmentShader: `
      uniform mat4 projectionMatrix;
      uniform sampler2D uMap; uniform sampler2D uNear; uniform vec3 uEye;
      uniform vec4 uBodies[${BODIES}]; uniform int uBodyCount; uniform vec3 uAway;
      varying vec3 vTo;
      void main() {
        vec3 to = normalize(vTo);
        vec2 at = vec2(0.5 + atan(to.x, -to.z) / 6.28318530718, 0.5 - asin(clamp(to.y, -1.0, 1.0)) / 3.14159265359);
        vec3 c = texture2D(uMap, at).rgb;
        vec3 p = uEye + to * uEye.y / max(texture2D(uNear, at).r, 0.001);      // where in the world this dot is
        float shade = 1.0;
        for (int i = 0; i < ${BODIES}; i++) {
          if (i >= uBodyCount) break;
          vec4 b = uBodies[i];
          vec2 d = p.xz - b.xz;
          if (dot(d, d) > b.w * b.w * 25.0) continue;
          float up = b.y - p.y;                                          // how far its feet are above this spot
          float level = smoothstep(-1.5 * b.w, -0.4 * b.w, up) * (1.0 - smoothstep(0.0, 2.2, up));
          float under = 1.0 - smoothstep(b.w * 0.3, b.w * 1.35, length(d));
          float along = clamp(dot(d, uAway.xy), 0.0, uAway.z * b.w);      // and a longer, fainter one away from the light
          float drawn = 1.0 - smoothstep(b.w * 0.35, b.w * 1.3, length(d - uAway.xy * along));
          shade *= 1.0 - level * max(0.62 * under, 0.3 * drawn * (1.0 - along / (uAway.z * b.w + 0.001) * 0.7));
        }
        gl_FragColor = vec4(c * shade, 1.0);
        vec4 depth = projectionMatrix * viewMatrix * vec4(p, 1.0);
        gl_FragDepth = clamp(0.5 + 0.5 * depth.z / depth.w, 0.0, 0.9999999);
        #include <colorspace_fragment>
      }`,
  });
}

// The picture on the inside of a ball, brightened: what the glossy cast mirrors.
function mirrorBall(map, radius, strength) {
  const nu = 96, nv = 48, pos = [], uv = [], idx = [];
  for (let j = 0; j <= nv; j++) for (let i = 0; i <= nu; i++) {
    const d = skyDirection((i / nu - 0.5) * 360, (0.5 - j / nv) * 180).multiplyScalar(radius);
    pos.push(d.x, d.y, d.z);
    uv.push(i / nu, j / nv);
  }
  for (let j = 0; j < nv; j++) for (let i = 0; i < nu; i++) {
    const a = j * (nu + 1) + i, b = a + 1, d = a + nu + 1, c = d + 1;
    idx.push(a, d, c, a, c, b);
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  geo.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
  geo.setIndex(idx);
  return new THREE.Mesh(geo, new THREE.MeshBasicMaterial({ map, color: new THREE.Color().setScalar(strength), side: THREE.DoubleSide, depthWrite: false, depthTest: false, fog: false, toneMapped: false }));
}

// ---------------------------------------------------------------- light for the cast, read off the picture

const linear = v => { v /= 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };

// What lights the place: the colour of everything above and of everything below, and where the brightest part of it
// is (a sun behind a cloud, a glowing planet).
function lightOf(bitmap) {
  const copy = (from, w, h) => {
    const c = document.createElement('canvas');
    c.width = w; c.height = h;
    const ctx = c.getContext('2d', { willReadFrequently: w < 200 });
    ctx.imageSmoothingQuality = 'high';
    ctx.drawImage(from, 0, 0, w, h);
    return [c, ctx];
  };
  const W = 128, H = 64, [small] = copy(bitmap, 1024, 512), [, ctx] = copy(small, W, H);
  const px = ctx.getImageData(0, 0, W, H).data, above = [0, 0, 0, 0], below = [0, 0, 0, 0], spots = [];
  for (let j = 0; j < H; j++) {
    const lat = (0.5 - (j + 0.5) / H) * 180, share = Math.cos(rad(lat));
    for (let i = 0; i < W; i++) {
      const o = (j * W + i) * 4, rgb = [linear(px[o]), linear(px[o + 1]), linear(px[o + 2])], lum = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2];
      const half = lat > 0 ? above : below;
      for (let k = 0; k < 3; k++) half[k] += rgb[k] * share;
      half[3] += share;
      if (lat > -8 && lat < 80) spots.push({ lum, share, rgb, bearing: ((i + 0.5) / W - 0.5) * 360, lat });
    }
  }
  const mean = h => new THREE.Color(h[0] / h[3], h[1] / h[3], h[2] / h[3]), lumOf = k => 0.2126 * k.r + 0.7152 * k.g + 0.0722 * k.b;
  spots.sort((a, b) => b.lum - a.lum);
  const total = spots.reduce((n, s) => n + s.share, 0), dir = new THREE.Vector3(), color = [0, 0, 0, 0];
  for (const s of spots) {                  // the brightest fiftieth of the sky
    if (color[3] > total * 0.02) break;
    dir.addScaledVector(skyDirection(s.bearing, s.lat), s.share * (s.lum + 1e-4));
    for (let k = 0; k < 3; k++) color[k] += s.rgb[k] * s.share;
    color[3] += s.share;
  }
  const up = mean(above), down = mean(below), key = mean(color);
  return { up, down, key, dir: dir.normalize(), level: (lumOf(up) + lumOf(down)) / 2, bright: lumOf(key), small };
}

// a light's colour at full strength, not more than `most` coloured (a deep red lamp would leave green paint black)
function lampColor(c, most = 0.45) {
  const hsl = {}, out = c.clone();
  out.getHSL(hsl);
  const top = Math.max(out.r, out.g, out.b, 1e-4);
  out.multiplyScalar(1 / top);
  const low = Math.min(out.r, out.g, out.b);
  if (low < 1 - most) out.lerp(new THREE.Color(1, 1, 1), (1 - most - low) / (1 - low));
  return out;
}

// ---------------------------------------------------------------- the whole set

export async function buildSet(data, renderer) {
  const g = data.ground, eye = g.eye || 1.1, [W, H] = g.size || [];
  if (!g.around || !g.nearness || !(W > 8) || !(H > 4) || !(g.most > 0)) throw new Error('This world’s files are not ones the app can open.');
  const most = renderer.capabilities.maxTextureSize;
  const [near, bitmap] = await Promise.all([readNearness(g.nearness_url || g.nearness, g.size, g.most),
    fetch(g.around_url || g.around, { cache: 'no-cache' }).then(r => { if (!r.ok) throw new Error('This world’s picture is missing.'); return r.blob(); }).then(b => openPicture(b, most))]);
  const ground = new Ground(near, W, H, eye);

  const map = new THREE.Texture(bitmap);
  map.flipY = false;
  map.colorSpace = THREE.SRGBColorSpace;
  // The picture is never seen much smaller than it is, and the usual smaller copies of it (mipmaps) would only soften
  // it: it is drawn as it is.
  map.generateMipmaps = false;
  map.minFilter = map.magFilter = THREE.LinearFilter;
  map.wrapS = THREE.RepeatWrapping;              // its left edge goes on at its right edge
  map.needsUpdate = true;

  // Half-size numbers (16 bits each): every graphics chip can blend between those, and they are off by a few
  // millimetres at most where the cast walks.
  const halves = new Uint16Array(W * H);
  for (let i = 0; i < halves.length; i++) halves[i] = THREE.DataUtils.toHalfFloat(near[i]);
  const far = new THREE.DataTexture(halves, W, H, THREE.RedFormat, THREE.HalfFloatType);
  far.minFilter = far.magFilter = THREE.LinearFilter;
  far.wrapS = THREE.RepeatWrapping;
  far.needsUpdate = true;

  const light = lightOf(bitmap);
  const away = new THREE.Vector2(-light.dir.x, -light.dir.z), lean = away.length();
  const bodies = Array.from({ length: BODIES }, () => new THREE.Vector4(0, -100, 0, 0.1));
  const uniforms = { uMap: { value: map }, uNear: { value: far }, uEye: { value: new THREE.Vector3(0, eye, 0) }, uBodies: { value: bodies }, uBodyCount: { value: 0 },
    uAway: { value: new THREE.Vector3(lean ? away.x / lean : 0, lean ? away.y / lean : 0, clamp(1.1 * lean / Math.max(0.25, light.dir.y), 0.2, 2.4)) } };
  const ball = new THREE.Mesh(new THREE.SphereGeometry(20, 48, 32), setMaterial(uniforms));
  ball.position.y = eye;
  ball.frustumCulled = false;
  ball.renderOrder = 10;                          // after the cast, so what they cover need not be worked out
  ball.name = 'set';

  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x000000);
  scene.add(ball);

  // the lamps: the place's own light from above and below, its brightest part as the main light, and a soft one that
  // goes with the camera, stronger where the place is dark, so a face turned to the camera can be read
  const dark = 1 - clamp(light.level / 0.22, 0, 1);
  const L = { sky: 1.5, key: 1.7, fill: 0.5 + 0.75 * dark, mirror: 1.25 + 0.9 * dark, ...(data.light || {}) };
  const key = new THREE.DirectionalLight(lampColor(light.key, 0.55), L.key);
  key.position.copy(light.dir).multiplyScalar(30);
  if (key.position.y < 8) key.position.y = 8;
  const fill = new THREE.DirectionalLight(lampColor(light.up.clone().lerp(new THREE.Color(1, 1, 1), 0.6), 0.25), L.fill);
  scene.add(key, fill, fill.target, new THREE.HemisphereLight(lampColor(light.up), lampColor(light.down, 0.6), L.sky * (1 - 0.45 * dark)));

  // what the glossy cast mirrors: the picture itself, brightened, with a soft window of light where its light is
  const around = new THREE.Scene();
  const small = new THREE.CanvasTexture(light.small);                  // (a small copy: mirrored, it is blurred anyway)
  small.colorSpace = THREE.SRGBColorSpace;
  small.flipY = false;
  around.add(mirrorBall(small, 40, L.mirror));
  const glow = new THREE.Mesh(new THREE.PlaneGeometry(22, 14), new THREE.MeshBasicMaterial({ color: lampColor(light.key, 0.35).multiplyScalar(5), side: THREE.DoubleSide, depthTest: false }));
  glow.position.copy(key.position).normalize().multiplyScalar(22);
  glow.lookAt(0, 0, 0);
  around.add(glow);
  const pm = new THREE.PMREMGenerator(renderer), mirrored = pm.fromScene(around, 0.03);
  pm.dispose();
  around.traverse(o => { if (o.isMesh) { o.geometry.dispose(); o.material.dispose(); } });
  small.dispose();
  scene.environment = mirrored.texture;

  // ---------------------------------------------------------------- where somebody may go

  // not so near that one head fills the picture: through a long lens everybody looks bigger
  const film = { lens: 90, tilt: 0, turn: 0, shape: 1.75, ...(data.film || {}) };
  const nearest = Math.max(NEAREST * eye, 0.85 * film.shape / Math.tan(rad(film.lens) / 2)), reach = Math.min(g.reach || 14 * eye, (REACH - 2) * eye);
  const CLEAR = 0.6, STEEP = 1.0;                                     // how clear of the walls; metres up for each metre along
  const m2 = ground.cell * 0.5;
  const free = (x, z) => ground.read(ground.free, x, z);
  const slope = (f, x, z) => [(f(x + m2, z) - f(x - m2, z)) / (2 * m2), (f(x, z + m2) - f(x, z - m2)) / (2 * m2)];
  // take away the part of b's speed that goes against (nx, nz), the way out of a wall
  const along = (b, nx, nz) => { const v = b.vx * nx + b.vz * nz; if (v < 0) { b.vx -= v * nx; b.vz -= v * nz; } };
  // how much of somebody `tall` metres high who stands at (x, y, z) is hidden from the camera by the set: 0 to 1
  const hidden = (x, y, z, tall) => {
    const d = Math.hypot(x, z), sx = -z / d * tall * 0.32, sz = x / d * tall * 0.32;
    let n = 0;
    for (const up of [0.2, 0.55, 0.9]) for (const side of [-1, 0, 1]) {
      const px = x + sx * side, py = y + up * tall - eye, pz = z + sz * side, l = Math.hypot(px, py, pz);
      const i = Math.floor((0.5 + Math.atan2(px, -pz) / (2 * Math.PI)) * W), j = Math.floor((0.5 - Math.asin(py / l) / Math.PI) * H);
      if (near[clamp(j, 0, H - 1) * W + (i + W) % W] * (l - 0.15 * tall) > eye) n++;
    }
    return n / 9;
  };
  const tooSteep = (b, x, z) => {
    const h = ground.height(x, z), d = Math.hypot(x - b.okX, z - b.okZ);
    return h - ground.height(b.okX, b.okZ) > STEEP * d + 0.004 * eye && b.y < h - 0.02;       // in the air above it is all right
  };
  const world = {
    data, scene, height: (x, z) => ground.height(x, z), ground, grass: [], globes: [], blades: 0, light, ball,
    facts: { picture: [bitmap.width, bitmap.height], nearness: [W, H] },
    stand: { ...film, eye, nearest, reach },
    normal(x, z, out = new THREE.Vector3()) {
      const e = ground.cell * 0.6;
      return out.set(ground.height(x - e, z) - ground.height(x + e, z), 2 * e, ground.height(x, z - e) - ground.height(x, z + e)).normalize();
    },
    // b was just put somewhere: from here on, limit() knows where it last stood
    settle(b) { b.okX = b.x; b.okZ = b.z; },
    // b has moved: where it may not be, it goes along the edge instead, or stays where it was
    limit(b) {
      const was = Math.hypot(b.okX, b.okZ), low = Math.min(nearest, was), high = Math.max(reach, was), move = Math.hypot(b.x - b.okX, b.z - b.okZ);
      let x = b.x, z = b.z, ok = true;
      // a thing too steep to walk up: go round it
      if (tooSteep(b, x, z)) {
        const [gx, gz] = slope(world.height, (x + b.okX) / 2, (z + b.okZ) / 2), l = Math.hypot(gx, gz) || 1, nx = -gx / l, nz = -gz / l;
        const into = (x - b.okX) * nx + (z - b.okZ) * nz;
        if (into < 0) { x -= into * nx; z -= into * nz; }
        along(b, nx, nz);
        ok = !tooSteep(b, x, z);
      }
      // something that stands there: along it
      if (ok && free(x, z) < CLEAR && free(x, z) < free(b.okX, b.okZ)) {
        const [gx, gz] = slope(free, x, z), l = Math.hypot(gx, gz);
        if (l > 1e-4) {
          const back = Math.min((Math.min(CLEAR, free(b.okX, b.okZ)) - free(x, z)) / l, move + 0.02);
          x += gx / l * back; z += gz / l * back;
          along(b, gx / l, gz / l);
        } else ok = false;
      }
      // round the camera, not under it; and not out of sight
      const d = Math.hypot(x, z);
      if (d < low || d > high) {
        const to = d < low ? low : high, nx = d > 1e-6 ? x / d : 0, nz = d > 1e-6 ? z / d : -1, side = d < low ? 1 : -1;
        x = nx * to; z = nz * to;
        along(b, nx * side, nz * side);
      }
      if (!ok || free(x, z) < Math.min(CLEAR, free(b.okX, b.okZ)) - 0.02 || tooSteep(b, x, z)) { x = b.okX; z = b.okZ; b.vx *= 0.2; b.vz *= 0.2; }
      b.x = b.okX = x; b.z = b.okZ = z;
    },
    // the best place to stand for a wish: wish(x, y, z) says how far a spot is from what is wanted, less is better. Only
    // ground that was really seen counts, the more level the better, away from the places taken ([x, z, room]), and where
    // the camera sees all of whoever stands there (`tall` metres high), not only their feet.
    spot(wish, taken = [], room = 1, tall = 1) {
      let best = null;
      const c = ground.cell, e = Math.max(c, 0.45), wide = Math.ceil(reach * 0.95 / c);
      for (let j = -wide; j <= wide; j++) for (let i = -wide; i <= wide; i++) {
        const x = i * c, z = j * c, d = Math.hypot(x, z);
        if (d < nearest * 1.12 || d > reach * 0.95 || !ground.wasSeen(x, z) || free(x, z) < 0.95) continue;
        const h = ground.height(x, z), n = ground.height(x, z - e), s = ground.height(x, z + e), w = ground.height(x - e, z), o = ground.height(x + e, z);
        const uneven = Math.max(Math.abs(n - h), Math.abs(s - h), Math.abs(w - h), Math.abs(o - h)) / e;
        let cost = wish(x, h, z) + uneven * 2.5 + Math.max(0, uneven - 0.5) * 20;
        for (const [tx, tz, tr] of taken) cost += Math.max(0, room + tr - Math.hypot(x - tx, z - tz)) * 12;
        if (best && cost >= best[2]) continue;
        cost += hidden(x, h, z, tall) * 40;
        if (!best || cost < best[2]) best = [x, z, cost];
      }
      // no known ground that suits: side by side in front of the camera's spot, not all on one place
      const k = taken.length, side = k % 2 ? 1 : -1;
      return best ? [best[0], best[1]] : [side * Math.ceil(k / 2) * Math.max(0.6, room) * 2, -nearest * 1.6];
    },
    setBodies(list) {
      const n = Math.min(list.length, BODIES);
      for (let i = 0; i < n; i++) bodies[i].set(list[i].x, list[i].y, list[i].z, list[i].r);
      uniforms.uBodyCount.value = n;
    },
    setGrass() {},
    update(time, camera) {
      fill.position.copy(camera.position);
      fill.position.y += 1.0;
      camera.getWorldDirection(fill.target.position).multiplyScalar(6).add(camera.position);
    },
    dispose() {
      mirrored.dispose(); map.dispose(); far.dispose(); bitmap.close();
      ball.geometry.dispose(); ball.material.dispose();
    },
  };
  return world;
}
