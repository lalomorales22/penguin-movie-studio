// cast.js: the characters you can play, built in code from balls and eggs. No model files and no skeletons.
//
//   a Wellington   a small ridged ball of thick paint in one colour. It squishes, bounces and slides; it never walks.
//   the huddle     six Wellingtons. You steer the first; the others follow on springs, squash where they touch,
//                  and pile up when it stops.
//   Randall        a matte peach egg with a black outline. He waddles, tilts and flaps.
//   a beefcake     a glossy ball of marbled paint shaped like a round penguin. It hops as a rigid egg, stands on
//                  another one's head to make a tower, and slides on its belly.
//
// The paint on them is cut from the owner's own paintings (the small pictures in paint/).
//
// Each character is made of "figures" (what is drawn: one, or six for the huddle) and "bodies" (what moves and
// bumps: one for each figure). A figure's pose is a handful of plain numbers. They are all that is needed to draw
// it, so they are what a saved play keeps, 60 times a second.
import * as THREE from 'three';
import { rng, noise3, canvasTexture, hexBytes, marbleCanvas } from './world.js';

export const G = 22;          // how hard things fall, metres a second each second
const PERCH = 0.62;           // how near the middle of a head a rider has to be, as a share of that head's width

const clamp = (v, a, b) => v < a ? a : v > b ? b : v;
const wrap = a => { a = (a + Math.PI) % (2 * Math.PI); return (a < 0 ? a + 2 * Math.PI : a) - Math.PI; };   // an angle, the short way round
const ease = (rate, dt) => 1 - Math.exp(-rate * dt);

// ---------------------------------------------------------------- bodies: what moves and bumps

export class Body {
  constructor({ r, h, mass = 1, perch = false, bounce = 0 }) {
    Object.assign(this, { r, h, mass, perch, bounce, x: 0, y: 0, z: 0, vx: 0, vy: 0, vz: 0, dx: 0, dy: 0, dz: 0,
      grounded: true, support: null, landed: 0, pressH: 0, pressV: 0, owner: null });
  }
  get top() { return this.y + this.h; }
}

// One step for a body: falling, then the ground under it (or the head it stands on).
export function move(b, dt, env, gravity = 1) {
  const x0 = b.x, y0 = b.y, z0 = b.z, was = b.grounded;
  b.landed = 0;
  const s = b.support;
  if (s) {     // riding on a head: it goes where the one below goes, until it steps off the middle
    if (!s.perch || Math.hypot(b.x - s.x, b.z - s.z) > s.r * PERCH + 0.03 || b.y > s.top + 0.35) b.support = null;
    else { b.x += s.dx; b.z += s.dz; }
  }
  if (!b.grounded) b.vy -= G * gravity * dt;
  b.x += b.vx * dt; b.y += b.vy * dt; b.z += b.vz * dt;
  if (env.limit) env.limit(b);       // a place with walls: where it may not be, it goes along them
  let floor = env.height(b.x, b.z);
  if (b.support) floor = Math.max(floor, b.support.top);
  if (b.y <= floor || (was && b.vy <= 0 && b.y - floor < 0.3)) {    // on the ground, and staying on it down a slope
    if (!was) b.landed = Math.max(0.01, -b.vy);
    b.y = floor; b.vy = 0; b.grounded = true;
  } else b.grounded = false;
  b.dx = b.x - x0; b.dy = b.y - y0; b.dz = b.z - z0;
}

// Bodies are balls that may not overlap: push every overlapping pair apart, the lighter one further. One that
// comes down on the middle of a head that can be stood on stays there (that is how a tower is made).
export function collide(bodies) {
  for (const b of bodies) { b.pressH = 0; b.pressV = 0; }
  for (let i = 0; i < bodies.length; i++) {
    for (let j = i + 1; j < bodies.length; j++) {
      const a = bodies[i], b = bodies[j], dx = a.x - b.x, dz = a.z - b.z, rr = a.r + b.r, flat2 = dx * dx + dz * dz;
      if (flat2 > rr * rr) continue;
      const dy = (a.y + a.r) - (b.y + b.r), d2 = flat2 + dy * dy;
      if (d2 >= rr * rr) continue;
      const up = dy >= 0 ? a : b, low = dy >= 0 ? b : a;
      if (up.support === low) { low.pressV += 0.03; continue; }
      if (low.perch && up.vy <= 0.5 && flat2 < (low.r * PERCH) ** 2 && up.y > low.top - 0.28 * low.h) {
        if (!up.grounded || up.support !== low) up.landed = Math.max(up.landed, 0.01, -up.vy);
        up.support = low; up.y = low.top; up.vy = 0; up.grounded = true;
        low.pressV += 0.05;
        continue;
      }
      const d = Math.sqrt(d2) || 0.001, over = rr - d, nx = dx / d, ny = dy / d, nz = dz / d;   // n points from b to a
      const own = a.owner && a.owner === b.owner;      // two of one huddle: the one that is steered is not pushed by its own
      const wa = own && a === a.owner.main ? 0 : own && b === b.owner.main ? 1 : b.mass / (a.mass + b.mass), wb = 1 - wa;
      a.x += nx * over * wa; a.z += nz * over * wa;
      b.x -= nx * over * wb; b.z -= nz * over * wb;
      if (!up.grounded || Math.abs(ny) > 0.5) up.y += Math.abs(ny) * over;     // only the upper one is lifted
      const vn = (a.vx - b.vx) * nx + (a.vy - b.vy) * ny + (a.vz - b.vz) * nz;
      if (vn < 0) {      // going into each other: take that part of their speed away, with a little bounce for soft ones
        const k = vn * (1 + Math.min(a.bounce, b.bounce));
        a.vx -= k * nx * wa; a.vz -= k * nz * wa; b.vx += k * nx * wb; b.vz += k * nz * wb;
        if (up === a) a.vy -= k * ny * (wa > 0 ? 1 : 0); else b.vy += k * ny * (wb > 0 ? 1 : 0);   // (nor is the steered one lifted by its own)
      }
      const flat = over * Math.hypot(nx, nz), tall = over * Math.abs(ny);
      a.pressH += flat; b.pressH += flat; low.pressV += tall;
    }
  }
}

// ---------------------------------------------------------------- paint: the owner's paintings, wrapped round a ball

function loadImage(url) {
  return new Promise((done, fail) => {
    const img = new Image();
    img.onload = () => done(img);
    img.onerror = () => fail(new Error('A picture of the paint is missing: ' + url));
    img.src = url;
  });
}

// The small crops of paint, read as numbers: { name: { width, height, data } }.
export async function loadPaint(base = '/worlds/paint/') {
  const names = ['beefcake-1', 'beefcake-2', 'beefcake-3', 'beefcake-4', 'beefcake-5', 'beefcake-6', 'beefcake-7', 'randall', 'wellington'];
  const out = {};
  await Promise.all(names.map(async name => {
    const img = await loadImage(base + name + '.jpg');
    const c = document.createElement('canvas');
    c.width = img.naturalWidth; c.height = img.naturalHeight;
    const ctx = c.getContext('2d', { willReadFrequently: true });
    ctx.drawImage(img, 0, 0);
    out[name] = { image: img, width: c.width, height: c.height, data: ctx.getImageData(0, 0, c.width, c.height).data };
  }));
  return out;
}

// A beefcake's coat: poured paint in swirls of its own colours, with the owner's real paint laid over it: the
// light and dark of a crop of one of the paintings (its cells, runs and glitter) and a little of its colour.
// A flat crop cannot be wrapped round a ball without pinching at the top and bottom, so it is laid on from three
// sides (front, side, top) and blended where they meet. All of it is baked into one picture.
function bakePaint(src, colors, { seed = 1, width = 512, height = 256, scale = 0.7, glitter = 260, own = 0.2 } = {}) {
  const canvas = marbleCanvas(colors, seed * 17 + 3, width, height, { scale: 1.05, warp: 1.25, cycles: 1.25, sharp: 0.16, veins: 0.22 });
  const ctx = canvas.getContext('2d'), img = ctx.getImageData(0, 0, width, height), px = img.data;
  const r = rng(seed), ox = r() * 2, oy = r() * 2, oz = r() * 2;
  const W = src.width, H = src.height, S = src.data;
  let mean = 0;
  for (let i = 0; i < W * H; i++) mean += 0.299 * S[i * 4] + 0.587 * S[i * 4 + 1] + 0.114 * S[i * 4 + 2];
  mean /= W * H;
  const acc = [0, 0, 0];
  const sample = (u, v, weight) => {      // the crop, mirrored back and forth so it has no edge
    u = Math.abs(u % 2); v = Math.abs(v % 2);
    if (u > 1) u = 2 - u;
    if (v > 1) v = 2 - v;
    const o = (Math.min(H - 1, Math.floor(v * H)) * W + Math.min(W - 1, Math.floor(u * W))) * 4;
    acc[0] += S[o] * weight; acc[1] += S[o + 1] * weight; acc[2] += S[o + 2] * weight;
  };
  for (let j = 0; j < height; j++) {
    const th = Math.PI * (j + 0.5) / height, st = Math.sin(th), y = Math.cos(th);
    for (let i = 0; i < width; i++) {
      const ph = 2 * Math.PI * (i + 0.5) / width, x = -Math.cos(ph) * st, z = Math.sin(ph) * st;
      const wx = x ** 6, wy = y ** 6, wz = z ** 6, sum = wx + wy + wz;
      acc[0] = acc[1] = acc[2] = 0;
      sample(z * scale + ox, y * scale + oy, wx / sum);
      sample(x * scale + oy, z * scale + oz, wy / sum);
      sample(x * scale + oz, y * scale + ox, wz / sum);
      const lum = 0.299 * acc[0] + 0.587 * acc[1] + 0.114 * acc[2], o = (j * width + i) * 4;
      const k = clamp(0.5 + 0.55 * lum / mean, 0.6, 1.75);
      for (let c = 0; c < 3; c++) px[o + c] = (px[o + c] * (1 - own) + (lum + (acc[c] - lum) * 1.8) * own) * k;
    }
  }
  ctx.putImageData(img, 0, 0);
  ctx.fillStyle = '#ffffff';
  for (let i = 0; i < glitter; i++) {            // flecks of glitter, fewer toward the top and bottom of the picture
    const v = Math.acos(1 - 2 * r()) / Math.PI;
    ctx.globalAlpha = 0.5 + 0.5 * r();
    ctx.fillRect(r() * width, v * height, 1.2, 1.2);
  }
  ctx.globalAlpha = 1;
  return canvas;
}

// An oval painted on a picture that wraps round a ball or an egg: az is degrees round from the front, lat degrees up
// from the middle, and the two halves are how far it reaches sideways and up, in degrees as seen from the middle of
// the ball. It is worked out on the ball, spot by spot, so it comes out as a true oval wherever it is.
function ovalOn(ctx, az, lat, halfAz, halfLat, fill, line = 0) {
  const W = ctx.canvas.width, H = ctx.canvas.height, D = Math.PI / 180;
  const a = az * D, l = lat * D, ha = (halfAz + line) * D, hl = (halfLat + line) * D, reach = Math.max(ha, hl) * 1.08;
  const mid = [Math.sin(a) * Math.cos(l), Math.sin(l), Math.cos(a) * Math.cos(l)];
  const east = [Math.cos(a), 0, -Math.sin(a)], north = [-Math.sin(a) * Math.sin(l), Math.cos(l), -Math.cos(a) * Math.sin(l)];
  const spread = Math.min(Math.PI * 0.95, reach / Math.max(0.15, Math.cos(Math.min(1.4, Math.abs(l) + reach))));
  const x0 = clamp(Math.floor((0.25 + (a - spread) / (2 * Math.PI)) * W), 0, W), x1 = clamp(Math.ceil((0.25 + (a + spread) / (2 * Math.PI)) * W), 0, W);
  const y0 = clamp(Math.floor((0.5 - (l + reach) / Math.PI) * H), 0, H), y1 = clamp(Math.ceil((0.5 - (l - reach) / Math.PI) * H), 0, H);
  if (x1 <= x0 || y1 <= y0) return;
  const [R, Gn, B] = hexBytes(fill), img = ctx.getImageData(x0, y0, x1 - x0, y1 - y0), px = img.data;
  const edge = Math.min(ha, hl) / (Math.PI / H);       // how many dots of the picture the shorter half is: for a soft edge
  for (let y = y0; y < y1; y++) {
    const th = (0.5 - (y + 0.5) / H) * Math.PI, ct = Math.cos(th), sy = Math.sin(th);
    for (let x = x0; x < x1; x++) {
      const ph = ((x + 0.5) / W - 0.25) * 2 * Math.PI, dx = Math.sin(ph) * ct, dz = Math.cos(ph) * ct;
      const along = dx * mid[0] + sy * mid[1] + dz * mid[2];
      if (along <= 0) continue;
      const u = Math.atan2(dx * east[0] + dz * east[2], along), v = Math.atan2(dx * north[0] + sy * north[1] + dz * north[2], along);
      const cover = clamp((1 - Math.hypot(u / ha, v / hl)) * edge + 0.5, 0, 1);
      if (cover <= 0) continue;
      const o = ((y - y0) * (x1 - x0) + (x - x0)) * 4;
      px[o] += (R - px[o]) * cover; px[o + 1] += (Gn - px[o + 1]) * cover; px[o + 2] += (B - px[o + 2]) * cover;
    }
  }
  ctx.putImageData(img, x0, y0);
}

// The ridges of thick paint, from a crop of one of the painted blobs: its light and dark as bumps.
function ridgeCanvases(src) {
  const W = src.width, H = src.height, lum = new Float32Array(W * H);
  let lo = 255, hi = 0;
  for (let i = 0; i < W * H; i++) {
    lum[i] = 0.299 * src.data[i * 4] + 0.587 * src.data[i * 4 + 1] + 0.114 * src.data[i * 4 + 2];
    lo = Math.min(lo, lum[i]); hi = Math.max(hi, lum[i]);
  }
  const bump = document.createElement('canvas'), tone = document.createElement('canvas');
  bump.width = tone.width = W * 2; bump.height = tone.height = H * 2;
  const bctx = bump.getContext('2d'), tctx = tone.getContext('2d');
  const bi = bctx.createImageData(W * 2, H * 2), ti = tctx.createImageData(W * 2, H * 2);
  for (let y = 0; y < H * 2; y++) {
    for (let x = 0; x < W * 2; x++) {     // laid down twice each way, mirrored, so it joins up with itself
      const sx = x < W ? x : 2 * W - 1 - x, sy = y < H ? y : 2 * H - 1 - y;
      const v = clamp((lum[sy * W + sx] - lo) / Math.max(1, hi - lo), 0, 1), o = (y * W * 2 + x) * 4;
      bi.data[o] = bi.data[o + 1] = bi.data[o + 2] = v * 255; bi.data[o + 3] = 255;
      const t = 200 + v * 55;
      ti.data[o] = ti.data[o + 1] = ti.data[o + 2] = t; ti.data[o + 3] = 255;
    }
  }
  bctx.putImageData(bi, 0, 0);
  tctx.putImageData(ti, 0, 0);
  return { bump, tone };
}

// ---------------------------------------------------------------- shapes

// An egg: a ball made taller, and fatter low down (fat > 0) so it sits. Its middle is at the origin.
function eggPoint(dx, dy, dz, wide, tall, fat) {
  const f = 1 - fat * dy;
  return [dx * wide * f, dy * tall / 2, dz * wide * f];
}
function eggGeometry(wide, tall, fat, segments = 48, rows = 32) {
  const g = new THREE.SphereGeometry(1, segments, rows), pos = g.attributes.position;
  for (let i = 0; i < pos.count; i++) pos.setXYZ(i, ...eggPoint(pos.getX(i), pos.getY(i), pos.getZ(i), wide, tall, fat));
  g.computeVertexNormals();
  fixSeam(g, segments, rows);
  return g;
}
// computeVertexNormals leaves a visible line where a ball's skin is joined to itself: give both sides the same normal
function fixSeam(g, segments, rows) {
  const n = g.attributes.normal;
  for (let row = 0; row <= rows; row++) {
    const a = row * (segments + 1), b = a + segments;
    const x = n.getX(a) + n.getX(b), y = n.getY(a) + n.getY(b), z = n.getZ(a) + n.getZ(b), l = Math.hypot(x, y, z) || 1;
    n.setXYZ(a, x / l, y / l, z / l); n.setXYZ(b, x / l, y / l, z / l);
  }
}
// A spot on an egg's skin: az is degrees round from the front (+z) toward +x, lat is degrees up from the middle.
function onEgg(az, lat, shape, lift = 0) {
  const a = az * Math.PI / 180, l = lat * Math.PI / 180;
  const d = new THREE.Vector3(Math.sin(a) * Math.cos(l), Math.sin(l), Math.cos(a) * Math.cos(l));
  const p = new THREE.Vector3(...eggPoint(d.x, d.y, d.z, shape.wide, shape.tall, shape.fat));
  const e = 0.01;      // which way the skin faces there: from two nearby spots
  const pa = new THREE.Vector3(...eggPoint(Math.sin(a + e) * Math.cos(l), Math.sin(l), Math.cos(a + e) * Math.cos(l), shape.wide, shape.tall, shape.fat));
  const pl = new THREE.Vector3(...eggPoint(Math.sin(a) * Math.cos(l + e), Math.sin(l + e), Math.cos(a) * Math.cos(l + e), shape.wide, shape.tall, shape.fat));
  const normal = pa.sub(p).cross(pl.sub(p)).normalize();
  if (normal.dot(d) < 0) normal.negate();
  return { position: p.addScaledVector(normal, lift), normal };
}
function stick(mesh, spot, ahead = 0) {       // put a part on the skin, its own front (+z) facing out (or partly ahead)
  mesh.position.copy(spot.position);
  mesh.quaternion.setFromUnitVectors(FRONT, ahead ? spot.normal.clone().lerp(FRONT, ahead).normalize() : spot.normal);
  return mesh;
}
const FRONT = new THREE.Vector3(0, 0, 1);
function ball(rx, ry, rz, material, segments = 20) {
  const m = new THREE.Mesh(new THREE.SphereGeometry(1, segments, Math.max(8, segments * 0.7 | 0)), material);
  m.scale.set(rx, ry, rz);
  return m;
}
const BLACK = new THREE.MeshBasicMaterial({ color: 0x050505, side: THREE.BackSide });
function outlined(mesh, by = 1.05) {     // a black outline: the same shape a little bigger, seen only from inside
  const hull = new THREE.Mesh(mesh.geometry, BLACK);
  hull.scale.setScalar(by);
  mesh.add(hull);
  return mesh;
}

// An eye: a glossy white dome with a tiny black pupil, and for the beefcakes a thick black ring round it.
const EYE_WHITE = new THREE.MeshPhysicalMaterial({ color: 0xffffff, roughness: 0.18, clearcoat: 1, clearcoatRoughness: 0.05 });
const EYE_BLACK = new THREE.MeshStandardMaterial({ color: 0x060606, roughness: 0.35 });
function makeEye(r, { ring = 0, pupil = 0.2 } = {}) {
  const eye = new THREE.Group();
  if (ring) { const m = ball(r * (1 + ring), r * (1 + ring), r * 0.3, EYE_BLACK, 24); m.position.z = -r * 0.12; eye.add(m); }
  eye.add(ball(r, r, r * 0.6, EYE_WHITE, 24));
  const dot = ball(r * pupil, r * pupil, r * pupil * 0.5, EYE_BLACK, 12);
  eye.add(dot);
  eye.userData = { r, dot, home: [0, 0] };
  lookEye(eye, 0, 0);
  return eye;
}
function lookEye(eye, x, y) {      // move the pupil over the dome: x and y from -1 to 1
  const { r, dot, home } = eye.userData, px = clamp(home[0] + x * 0.45, -0.72, 0.72), py = clamp(home[1] + y * 0.45, -0.72, 0.72);
  dot.position.set(px * r, py * r, r * 0.6 * Math.sqrt(Math.max(0.05, 1 - px * px - py * py)));
}

// ---------------------------------------------------------------- figures: what is drawn

class Figure {
  constructor(id, kind, name, keys) {
    Object.assign(this, { id, kind, name, group: new THREE.Group(), pose: {}, prev: {}, mix: {} });
    for (const k of keys) this.pose[k] = this.prev[k] = this.mix[k] = 0;
    this.pose.sq = this.prev.sq = 1;
  }
  keep() { Object.assign(this.prev, this.pose); }              // at the start of a step: remember how it stood
  draw(alpha) {                                                // between two steps: stand in between
    const m = this.mix, a = this.prev, b = this.pose;
    for (const k in b) m[k] = a[k] + (b[k] - a[k]) * alpha;
    this.apply(m);
  }
  show(pose) { Object.assign(this.pose, pose); this.keep(); this.apply(this.pose); }   // put it exactly like this (a replay)
}

const BLOB_KEYS = ['x', 'y', 'z', 'yaw', 'sq', 'st', 'pitch', 'roll', 'blink', 'lx', 'ly'];
let ridgeTextures = null, mouthTexture = null;

class BlobFigure extends Figure {
  constructor(id, name, { color, seed = 1, radius = 0.21, paint }) {
    super(id, 'wellington', name, BLOB_KEYS);
    this.pose.st = this.prev.st = 1;
    this.radius = radius;
    this.color = color;
    if (!ridgeTextures) {
      const { bump, tone } = ridgeCanvases(paint.wellington);
      ridgeTextures = { bump: canvasTexture(bump, { repeat: true, color: false }), tone: canvasTexture(tone, { repeat: true }) };
      for (const t of Object.values(ridgeTextures)) t.repeat.set(3, 2);
    }
    // a dollop: a ball with a flatter underside and a few lumps, sitting on y = 0
    const geo = new THREE.SphereGeometry(1, 40, 28), pos = geo.attributes.position, n = noise3(seed * 13 + 5);
    for (let i = 0; i < pos.count; i++) {
      let x = pos.getX(i), y = pos.getY(i), z = pos.getZ(i);
      const lump = 1 + 0.13 * (n(x * 1.6 + 3, y * 1.6 + 7, z * 1.6 + 11) - 0.5) + 0.05 * (n(x * 4 + 1, y * 4 + 2, z * 4 + 3) - 0.5);
      x *= lump; z *= lump; y *= lump;
      if (y < -0.5) y = -0.5 + (y + 0.5) * 0.5;
      pos.setXYZ(i, x * 1.04, y + 0.78, z * 1.04);
    }
    geo.computeVertexNormals();
    fixSeam(geo, 40, 28);
    const dark = new THREE.Color(color).getHSL({}).l < 0.12;
    this.skin = new THREE.Mesh(geo, new THREE.MeshPhysicalMaterial({ color, map: ridgeTextures.tone, bumpMap: ridgeTextures.bump, bumpScale: 3.5,
      emissive: color, emissiveIntensity: dark ? 0.05 : 0.3, roughness: dark ? 0.32 : 0.42, clearcoat: 0.6, clearcoatRoughness: 0.3, envMapIntensity: 0.55 }));
    this.jelly = new THREE.Group();
    this.jelly.add(this.skin);
    const shape = { wide: 1.04, tall: 2, fat: 0 }, r = rng(seed * 7 + 1);
    this.eyes = [-1, 1].map(side => {
      const eye = makeEye(0.185, { pupil: 0.3 }), spot = onEgg(side * (20 + r() * 4), 9 + r() * 5, shape, -0.03);
      spot.position.y += 0.78;
      eye.userData.home = [-side * 0.12 * r(), -0.1 + 0.2 * r()];
      this.jelly.add(stick(eye, spot, 0.3));
      return eye;
    });
    if (!mouthTexture) mouthTexture = canvasTexture(mouthCanvas());
    const mouth = new THREE.Mesh(new THREE.PlaneGeometry(0.36, 0.225), new THREE.MeshStandardMaterial({ map: mouthTexture, alphaTest: 0.5, roughness: 0.45 }));
    const spot = onEgg(0, -13, shape, 0.035);
    spot.position.y += 0.78;
    this.jelly.add(stick(mouth, spot));
    this.jelly.scale.setScalar(radius);
    this.shape = new THREE.Group();        // squash and stretch happen here, from the ground up
    this.shape.add(this.jelly);
    this.group.add(this.shape);
  }
  apply(p) {
    const k = 1 / Math.sqrt(Math.max(0.05, p.sq * p.st));
    this.group.position.set(p.x, p.y, p.z);
    this.group.rotation.y = p.yaw;
    this.shape.scale.set(k, p.sq, p.st * k);
    this.shape.rotation.set(p.pitch, 0, p.roll);
    for (const eye of this.eyes) { eye.scale.y = 1 - 0.93 * p.blink; lookEye(eye, p.lx, p.ly); }
  }
}

function mouthCanvas() {      // a tiny red mouth with little white teeth
  const c = document.createElement('canvas');
  c.width = 128; c.height = 80;
  const ctx = c.getContext('2d');
  ctx.beginPath(); ctx.ellipse(64, 42, 50, 30, 0, 0, Math.PI * 2);
  ctx.fillStyle = '#16060a'; ctx.fill();
  ctx.beginPath(); ctx.ellipse(64, 43, 42, 23, 0, 0, Math.PI * 2);
  ctx.fillStyle = '#e8252f'; ctx.fill();
  ctx.fillStyle = '#ffffff';
  for (const x of [38, 57, 76]) { ctx.beginPath(); ctx.roundRect(x, 21, 15, 17, 4); ctx.fill(); }
  ctx.beginPath(); ctx.ellipse(64, 56, 20, 8, 0, 0, Math.PI * 2);
  ctx.fillStyle = '#ff7d86'; ctx.fill();
  return c;
}

const EYE_AZ = 24, EYE_LAT = 7;      // where Randall's eye patches sit: degrees round from the front, and up from the middle
const RANDALL_KEYS = ['x', 'y', 'z', 'yaw', 'sq', 'pitch', 'roll', 'blink', 'lx', 'ly', 'flapL', 'flapR', 'footL', 'footR', 'bob'];

class RandallFigure extends Figure {
  constructor(id, name, { paint, size = 1 }) {
    super(id, 'randall', name, RANDALL_KEYS);
    const shape = this.shapeOf = { wide: 0.4 * size, tall: 0.92 * size, fat: 0.2 };
    const peach = new THREE.MeshStandardMaterial({ color: 0xf6c088, roughness: 0.88 });
    this.faces = [faceTexture(paint.randall, false), faceTexture(paint.randall, true)];
    this.skinMaterial = new THREE.MeshStandardMaterial({ map: this.faces[0], roughness: 0.9 });
    const body = outlined(new THREE.Mesh(eggGeometry(shape.wide, shape.tall, shape.fat, 56, 36), this.skinMaterial), 1.04);
    this.tilt = new THREE.Group();          // he tilts and rocks about his middle
    this.tilt.position.y = shape.tall / 2;
    this.tilt.add(body);
    const s = size;
    const beak = outlined(ball(0.042 * s, 0.03 * s, 0.04 * s, new THREE.MeshStandardMaterial({ color: 0xf2575c, roughness: 0.7 })), 1.2);
    this.tilt.add(stick(beak, onEgg(0, -5, shape, 0.01 * s)));
    this.pupils = [-1, 1].map(side => {
      const dot = ball(0.017 * s, 0.017 * s, 0.008 * s, EYE_BLACK, 12);
      dot.userData = { side };
      this.tilt.add(dot);
      return dot;
    });
    this.flippers = [-1, 1].map(side => {
      const pivot = new THREE.Group(), flipper = outlined(ball(0.05 * s, 0.14 * s, 0.085 * s, peach), 1.09);
      flipper.position.y = -0.11 * s;
      pivot.add(flipper);
      pivot.position.copy(onEgg(side * 88, -20, shape, -0.01 * s).position);
      pivot.userData = { side };
      this.tilt.add(pivot);
      return pivot;
    });
    const orange = new THREE.MeshStandardMaterial({ color: 0xf28a1e, roughness: 0.75 });
    this.feet = [-1, 1].map(side => {
      const foot = new THREE.Group();
      foot.add(outlined(ball(0.07 * s, 0.032 * s, 0.1 * s, orange), 1.1));
      for (const t of [-1, 0, 1]) {         // three toes
        const toe = ball(0.024 * s, 0.022 * s, 0.05 * s, orange, 10);
        toe.position.set(t * 0.042 * s, 0, 0.085 * s);
        toe.rotation.y = t * 0.35;
        foot.add(toe);
      }
      foot.userData = { side, home: new THREE.Vector3(side * 0.15 * s, 0.03 * s, 0.1 * s) };
      this.group.add(foot);
      return foot;
    });
    this.group.add(this.tilt);
    this.size = size;
  }
  apply(p) {
    const s = this.size, shape = this.shapeOf, k = 1 / Math.sqrt(Math.max(0.05, p.sq));
    this.group.position.set(p.x, p.y, p.z);
    this.group.rotation.y = p.yaw;
    this.tilt.position.y = shape.tall / 2 * p.sq + p.bob;
    this.tilt.rotation.set(p.pitch, 0, p.roll);
    this.tilt.scale.set(k, p.sq, k);
    const blinking = p.blink > 0.5;
    if (this.skinMaterial.map !== this.faces[blinking ? 1 : 0]) this.skinMaterial.map = this.faces[blinking ? 1 : 0];
    for (const dot of this.pupils) {
      dot.visible = !blinking;
      stick(dot, onEgg(dot.userData.side * (EYE_AZ - 2) + p.lx * 7, EYE_LAT + p.ly * 3.4, shape, 0.004 * s));
    }
    for (const f of this.flippers) f.rotation.z = f.userData.side * (0.22 + 1.5 * (f.userData.side < 0 ? p.flapL : p.flapR));
    for (const f of this.feet) {
      const lift = f.userData.side < 0 ? p.footL : p.footR;
      f.position.copy(f.userData.home);
      f.position.y += lift * 0.07 * s;
      f.position.z += (lift - 0.3) * 0.05 * s;
      f.rotation.x = -lift * 0.5;
    }
  }
}

// Randall's face, painted on his skin: yellow oval eye patches ringed in blue, and a teal oval under the beak, all
// outlined in black. The picture wraps round the egg, so an oval is drawn wider the further it is from the middle.
function faceTexture(peachPaint, blinking) {
  const W = 1024, H = 512, c = document.createElement('canvas');
  c.width = W; c.height = H;
  const ctx = c.getContext('2d');
  ctx.fillStyle = '#f6c088';
  ctx.fillRect(0, 0, W, H);
  ctx.globalAlpha = 0.3;                  // the weave of the canvas the owner painted him on, kept faint
  ctx.globalCompositeOperation = 'multiply';
  for (let x = 0; x < W; x += 128) for (let y = 0; y < H; y += 128) ctx.drawImage(peachPaint.image, x, y, 128, 128);
  ctx.globalCompositeOperation = 'source-over';
  ctx.globalAlpha = 1;
  const oval = (...a) => ovalOn(ctx, ...a);
  for (const side of [-1, 1]) {
    oval(side * EYE_AZ, EYE_LAT, 16.5, 9, '#0a0a0a', 1.3);
    oval(side * EYE_AZ, EYE_LAT, 16.5, 9, '#2b5fb8');
    if (blinking) {
      oval(side * EYE_AZ, EYE_LAT, 13.4, 6.2, '#f0b877');
      oval(side * EYE_AZ, EYE_LAT - 1.2, 11, 0.8, '#0a0a0a');
    } else oval(side * EYE_AZ, EYE_LAT, 13.4, 6.2, '#ffe21c');
  }
  oval(0, -23, 18.5, 11.5, '#0a0a0a', 1.4);
  oval(0, -23, 18.5, 11.5, '#2bb5a6');
  const t = canvasTexture(c);
  t.anisotropy = 8;
  return t;
}

const BEEF_KEYS = ['x', 'y', 'z', 'yaw', 'sq', 'pitch', 'roll', 'blink', 'lx', 'ly'];
// A beefcake's coat, by number: which crop of the paintings lies over it, and the colours of its swirls (the film's).
const COATS = [
  [1, ['#14b8c6', '#ff4fa0', '#ffd21a', '#2a6cff', '#ff7a18', '#0fa38a']],     // teal, pink and yellow
  [3, ['#12b8a6', '#ffd21a', '#8fdc1a', '#ff8f2a', '#2a8cff']],                // teal and yellow
  [2, ['#ff5fb0', '#ffd34d', '#8a4dff', '#18c7b8', '#ff8f2a']],                // pink and yellow
  [5, ['#7a4dff', '#18b8c7', '#ff4fa0', '#3a7dff', '#c24dff']],                // purple and teal
  [6, ['#ff9a1a', '#ffd21a', '#ff5a7a', '#ff7a18', '#b8e01a']],                // orange and yellow
  [4, ['#2a8cff', '#14b8c6', '#6f4dff', '#12d8c6', '#ff4fb8']],                // blue
  [7, ['#ff4a5a', '#ff6fb8', '#3a7dff', '#ffb23a', '#12b8a6']],                // red and pink
  [3, ['#35d85a', '#ffe21a', '#12b8a6', '#ff7a1a', '#7a3cff']],                // green
  [1, ['#c2185b', '#8fd3f4', '#1f9d6b', '#f4e04d', '#ff6fa8']],                // the first painting's own: wine red, light blue, green
  [5, ['#ff7a18', '#ff3ea5', '#7a3cff', '#ffb23a', '#12d8c6']],                // orange and pink
];

class BeefcakeFigure extends Figure {
  constructor(id, name, { paint, crop = 1, colors, size = 1, seed = 1, belly = true }) {
    super(id, 'beefcake', name, BEEF_KEYS);
    const shape = this.shapeOf = { wide: 0.5 * size, tall: 1.02 * size, fat: 0.12 }, s = size, r = rng(seed * 11 + 3);
    const coat = bakePaint(paint['beefcake-' + (1 + (crop - 1) % 7)], colors || COATS[0][1], { seed });
    if (belly) {                            // the big round white belly, with the thin dark line the paintings give it
      const ctx = coat.getContext('2d');
      ovalOn(ctx, 0, -33, 31, 27, '#1a1016', 1.3);
      ovalOn(ctx, 0, -33, 31, 27, '#f7f4ec');
    }
    this.skin = new THREE.Mesh(eggGeometry(shape.wide, shape.tall, shape.fat, 56, 36), new THREE.MeshPhysicalMaterial({
      map: this.coat = canvasTexture(coat), emissive: 0xffffff, emissiveMap: this.coat, emissiveIntensity: 0.14, roughness: 0.32, clearcoat: 1, clearcoatRoughness: 0.1,
      envMapIntensity: 0.4 }));
    this.rock = new THREE.Group();          // it rocks and tips about its middle, like an egg-shaped toy
    this.rock.position.y = shape.tall / 2;
    this.rock.add(this.skin);
    this.eyes = [-1, 1].map(side => {
      const eye = makeEye(0.125 * s * (size < 0.8 ? 1.2 : 1), { ring: 0.2, pupil: 0.14 });
      eye.userData.home = [-side * (0.05 + 0.3 * r()), -0.25 + 0.5 * r()];     // tiny pupils that never quite agree
      this.rock.add(stick(eye, onEgg(side * 23, 16, shape, 0.0 * s), 0.4));
      return eye;
    });
    const orange = new THREE.MeshStandardMaterial({ color: 0xff8c14, roughness: 0.5 });
    this.rock.add(stick(outlined(ball(0.042 * s, 0.03 * s, 0.062 * s, orange, 14), 1.14), onEgg(0, 2, shape, 0.012 * s)));
    for (const side of [-1, 1]) {           // little orange feet, sticking out in front at the bottom
      const foot = new THREE.Group();
      foot.add(outlined(ball(0.085 * s, 0.038 * s, 0.1 * s, orange, 14), 1.1));
      for (const t of [-1, 0, 1]) {
        const toe = ball(0.028 * s, 0.026 * s, 0.05 * s, orange, 10);
        toe.position.set(t * 0.05 * s, 0, 0.085 * s);
        toe.rotation.y = t * 0.4;
        foot.add(toe);
      }
      foot.position.set(side * 0.17 * s, -shape.tall / 2 + 0.035 * s, 0.25 * s);
      foot.rotation.y = side * 0.25;
      this.rock.add(foot);
    }
    this.group.add(this.rock);
    this.size = size;
  }
  apply(p) {
    const k = 1 / Math.sqrt(Math.max(0.05, p.sq)), tall = this.shapeOf.tall;
    this.group.position.set(p.x, p.y, p.z);
    this.group.rotation.y = p.yaw;
    // lying on its belly its middle is as high as it is wide, standing it is half its height: nearly the same
    this.rock.position.y = tall / 2 * p.sq;
    this.rock.rotation.set(p.pitch, 0, p.roll);
    this.rock.scale.set(k, p.sq, k);
    for (const eye of this.eyes) { eye.scale.y = 1 - 0.93 * p.blink; lookEye(eye, p.lx, p.ly); }
  }
}

// ---------------------------------------------------------------- characters: how each one moves

// Blinking, and eyes that follow whoever is being played. The same for everyone.
class Alive {
  constructor(seed) { this.r = rng(seed * 101 + 9); this.next = 1 + this.r() * 4; this.t = 0; this.gaze = [0, 0]; this.gazeNext = 0; }
  step(dt, pose, body, env, played) {
    this.next -= dt;
    if (this.next <= 0) { this.t = 0.16; this.next = 1.6 + this.r() * 5; }
    if (this.t > 0) { this.t -= dt; pose.blink = Math.sin(clamp(1 - this.t / 0.16, 0, 1) * Math.PI); } else pose.blink = 0;
    let lx = 0, ly = 0;
    const who = env.played;
    if (!played && who && who !== body) {       // watch the one who is being played, when it is near
      const dx = who.x - body.x, dz = who.z - body.z, d = Math.hypot(dx, dz);
      if (d < 9) { lx = clamp(Math.sin(wrap(Math.atan2(dx, dz) - pose.yaw)) * 1.4, -1, 1); ly = clamp((who.y + who.h * 0.6 - body.y - body.h * 0.6) / Math.max(1, d), -0.6, 0.8); }
    } else {
      this.gazeNext -= dt;
      if (this.gazeNext <= 0) { this.gaze = [this.r() * 1.2 - 0.6, this.r() * 0.6 - 0.2]; this.gazeNext = 0.8 + this.r() * 2.5; }
      [lx, ly] = this.gaze;
    }
    const k = ease(9, dt);
    pose.lx += (lx - pose.lx) * k; pose.ly += (ly - pose.ly) * k;
  }
}

class Character {
  constructor(id, kind, name) { Object.assign(this, { id, kind, name, figures: [], bodies: [], played: false, inShot: true }); }
  get main() { return this.bodies[0]; }
  add(figure, body) { body.owner = this; this.figures.push(figure); this.bodies.push(body); return body; }
  keep() { for (const f of this.figures) f.keep(); }
  draw(alpha) { for (const f of this.figures) f.draw(alpha); }
  // put it somewhere, standing still, facing `yaw`
  place(x, z, yaw, env) {
    const b = this.main;
    Object.assign(b, { x, z, y: env.height(x, z), vx: 0, vy: 0, vz: 0, grounded: true, support: null });
    this.yaw = yaw;
    this.settle(env);
  }
  settle() { this.pose(); for (const f of this.figures) { f.keep(); f.apply(f.pose); } }
}

// ---- a Wellington: slides, squishes, bounces

const SLIDE = 2.7, DASH = 7.6, BOUNCE = 6.0;

class Blob {      // one blob's own way of moving: used by the lone Wellington and by each of the huddle
  constructor(figure, body, seed) {
    Object.assign(this, { figure, body, yaw: 0, sq: 1, sqV: 0, st: 1, stV: 0, pulse: seed, wait: 0, breath: seed * 1.7, hopAt: 0, alive: new Alive(seed) });
  }
  // steered: slide where the keys say, dash on Shift, bounce on Space
  drive(dt, inp, env) {
    const b = this.body, mag = inp ? Math.hypot(inp.mx, inp.mz) : 0, moving = mag > 0.05;
    this.wait -= dt;
    if (b.grounded) {
      if (moving) this.pulse += dt * 9.5;
      const beat = moving ? 1 + 0.38 * Math.sin(this.pulse) : 1;         // it moves in pulses, like something soft pulling itself along
      const grip = inp && inp.dash ? 1.0 : moving ? 6.5 : 2.3;           // with Shift held it has hardly any grip: it slides on
      const tx = moving ? inp.mx * SLIDE * beat : 0, tz = moving ? inp.mz * SLIDE * beat : 0;
      b.vx += (tx - b.vx) * ease(grip, dt); b.vz += (tz - b.vz) * ease(grip, dt);
      if (inp && inp.dashPressed && this.wait <= 0) {
        const dx = moving ? inp.mx / mag : Math.sin(this.yaw), dz = moving ? inp.mz / mag : Math.cos(this.yaw);
        b.vx = dx * DASH; b.vz = dz * DASH; this.wait = 0.5; this.stV += 9; this.dashed = true;
      }
      if (inp && inp.jumpPressed) this.jump(BOUNCE);
    } else if (moving) {
      b.vx += (inp.mx * SLIDE - b.vx) * ease(1.6, dt); b.vz += (inp.mz * SLIDE - b.vz) * ease(1.6, dt);
    }
    move(b, dt, env);
    if (b.landed) {
      this.sqV -= b.landed * 1.5;
      if (inp && inp.jump) this.jump(BOUNCE);                             // Space held: it keeps bouncing
      else if (b.landed > 2.2) { b.vy = b.landed * 0.48; b.grounded = false; b.support = null; }   // else two or three smaller bounces
    }
  }
  jump(speed) { const b = this.body; b.vy = speed; b.grounded = false; b.support = null; this.sqV += 5; this.jumped = true; }
  // following: pulled toward its place by a spring
  follow(dt, slot, env, lead) {
    const b = this.body, held = slot.y > env.height(slot.x, slot.z) + 0.06;    // a place up in the pile
    // the spring pulls it to its place; what slows it is how fast it goes compared with the leader, so it keeps up
    b.vx += (46 * (slot.x - b.x) - 11 * (b.vx - lead.vx)) * dt;
    b.vz += (46 * (slot.z - b.z) - 11 * (b.vz - lead.vz)) * dt;
    const sp = Math.hypot(b.vx, b.vz);
    if (sp > 10) { b.vx *= 10 / sp; b.vz *= 10 / sp; }
    if (held && Math.hypot(slot.x - b.x, slot.z - b.z) < 0.95) { b.vy += (70 * (slot.y - b.y) - 14 * b.vy) * dt; b.grounded = false; b.support = null; }   // it climbs as it comes near, over the ones on the ground
    if (this.hopAt && env.time >= this.hopAt) { this.hopAt = 0; if (b.grounded) this.jump(this.hopSpeed); }
    move(b, dt, env, held ? 0 : 1);
    if (b.landed) { this.sqV -= b.landed * 1.5; if (b.landed > 2.6) { b.vy = b.landed * 0.4; b.grounded = false; } }
  }
  // the jelly: squash and stretch on springs, the turn toward where it is going, the face
  after(dt, env, played, face) {
    const b = this.body, p = this.figure.pose, speed = Math.hypot(b.vx, b.vz);
    this.breath += dt;
    let want = b.grounded ? 1 - 0.035 * Math.sin(this.breath * 2.1) - clamp(b.pressV * 2.2, 0, 0.35) + clamp(b.pressH * 1.6, 0, 0.3)
                          : 1 + Math.min(0.3, Math.abs(b.vy) * 0.04);
    if (b.grounded && speed > 0.3) want -= 0.1 * Math.sin(this.pulse);
    this.sqV += (330 * (want - this.sq) - 9 * this.sqV) * dt;
    this.sq = clamp(this.sq + this.sqV * dt, 0.42, 1.7);
    const long = 1 + Math.min(0.5, speed * 0.055) + (b.grounded && speed > 0.3 ? 0.1 * Math.sin(this.pulse) : 0);
    this.stV += (210 * (long - this.st) - 15 * this.stV) * dt;
    this.st = clamp(this.st + this.stV * dt, 0.6, 1.9);
    if (speed > 0.35) this.yaw += wrap(Math.atan2(b.vx, b.vz) - this.yaw) * ease(9, dt);
    else if (face !== undefined) this.yaw += wrap(face - this.yaw) * ease(3, dt);
    Object.assign(p, { x: b.x, y: b.y, z: b.z, yaw: this.yaw, sq: this.sq, st: this.st, pitch: Math.min(0.22, speed * 0.028), roll: 0 });
    this.alive.step(dt, p, b, env, played);
  }
}

export const BLOB_COLOURS = { red: '#e8262a', yellow: '#ffd21e', teal: '#14b8a6', green: '#3bd13b', navy: '#2438c8', pink: '#ff5fa8', black: '#18161d', orange: '#ff7a1a' };

class Wellington extends Character {
  constructor(id, name, { paint, color = 'red', seed = 1 }) {
    super(id, 'wellington', name);
    const body = this.add(new BlobFigure(id, name, { color: BLOB_COLOURS[color] || color, seed, paint }), new Body({ r: 0.21, h: 0.37, mass: 0.5, bounce: 0.35 }));
    this.blob = new Blob(this.figures[0], body, seed);
    Object.assign(this, { eye: 0.3, arm: 3.0, look: 17 });       // small and low in the grass: the camera looks down on it more
  }
  pose() { this.blob.yaw = this.yaw; this.blob.after(0, { time: 0, played: null }, this.played); }
  step(dt, inp, env) {
    this.blob.drive(dt, inp, env);
    if (!inp && this.main.grounded && this.blob.alive.r() < dt * 0.12) this.blob.jump(2.6);    // left alone, a little hop now and then
    this.blob.after(dt, env, this.played, inp ? undefined : env.faceOf(this.main));
    this.yaw = this.blob.yaw;
  }
}

// ---- the huddle: six of them, the first steered, the rest on springs

// places beside and behind the leader while it moves: (to its side, behind it), in metres
const TRAIL = [[-0.34, -0.36], [0.34, -0.36], [-0.62, -0.72], [0, -0.78], [0.62, -0.72]];
// and when it stops: three behind and beside it on the ground, and two on top in the hollows between them
// (to its side, behind it, up). A little closer than they fit, so they squash where they touch.
const PILE = [[0.4, 0, 0], [0.2, -0.345, 0], [-0.2, -0.345, 0], [0.2, -0.115, 0.32], [-0.2, -0.115, 0.32]];

class Huddle extends Character {
  constructor(id, name, { paint, colors = ['yellow', 'teal', 'green', 'navy', 'pink', 'black'], seed = 1 }) {
    super(id, 'huddle', name);
    this.blobs = colors.map((c, i) => {
      const fig = new BlobFigure(`${id}.${i + 1}`, `${name} ${i + 1}`, { color: BLOB_COLOURS[c] || c, seed: seed * 10 + i, paint });
      return new Blob(fig, this.add(fig, new Body({ r: 0.21, h: 0.37, mass: 0.5, bounce: 0.35 })), seed * 10 + i);
    });
    Object.assign(this, { eye: 0.4, arm: 3.6, look: 15, tall: 0.7, still: 9, slots: this.blobs.slice(1).map(() => ({ x: 0, y: 0, z: 0 })) });
  }
  // where each follower should be, from where the leader is and which way it faces
  places(env, piled) {
    const lead = this.blobs[0], b = lead.body, s = Math.sin(lead.yaw), c = Math.cos(lead.yaw);
    this.slots.forEach((slot, i) => {
      const [side, back, up] = piled ? PILE[i] : [...TRAIL[i], 0];
      slot.x = b.x + side * c + back * s;
      slot.z = b.z - side * s + back * c;
      slot.y = (piled && up ? b.y : env.height(slot.x, slot.z)) + up;
    });
  }
  place(x, z, yaw, env) {
    this.blobs[0].yaw = yaw;
    Object.assign(this.main, { x, z, y: env.height(x, z), vx: 0, vy: 0, vz: 0, grounded: true, support: null });
    this.still = 9;
    this.places(env, true);
    this.blobs.slice(1).forEach((blob, i) => {
      Object.assign(blob.body, { ...this.slots[i], vx: 0, vy: 0, vz: 0, grounded: this.slots[i].y <= env.height(this.slots[i].x, this.slots[i].z) + 0.06, support: null });
      blob.yaw = yaw;
    });
    this.yaw = yaw;
    this.settle(env);
  }
  pose() { for (const blob of this.blobs) blob.after(0, { time: 0, played: null }, this.played); }
  step(dt, inp, env) {
    const lead = this.blobs[0];
    lead.jumped = lead.dashed = false;
    lead.drive(dt, inp, env);
    const speed = Math.hypot(lead.body.vx, lead.body.vz);
    this.still = speed < 0.4 && lead.body.grounded ? this.still + dt : 0;
    const piled = this.still > 0.6;
    this.places(env, piled);
    this.blobs.slice(1).forEach((blob, i) => {
      if (lead.jumped) { blob.hopAt = env.time + 0.07 * (i + 1); blob.hopSpeed = BOUNCE * (0.82 + 0.3 * blob.alive.r()); }   // they bounce after it, one by one
      blob.follow(dt, this.slots[i], env, lead.body);
    });
    if (!inp && lead.body.grounded && lead.alive.r() < dt * 0.1) lead.jump(2.4);
    const face = inp ? undefined : env.faceOf(lead.body);
    lead.after(dt, env, this.played, face);
    for (const blob of this.blobs.slice(1)) blob.after(dt, env, false, piled ? lead.yaw : undefined);
    this.yaw = lead.yaw;
  }
}

// ---- Randall: waddles, tilts, flaps

class Randall extends Character {
  constructor(id, name, { paint, size = 1, seed = 1 }) {
    super(id, 'randall', name);
    this.add(new RandallFigure(id, name, { paint, size }), new Body({ r: 0.4 * size, h: 0.92 * size, mass: 2, perch: true }));
    Object.assign(this, { yaw: 0, phase: 0, roll: 0, pitch: 0, sq: 1, sqV: 0, flap: 0, flapT: 0, flutter: 0, idleTilt: 0, idleNext: 2,
      alive: new Alive(seed + 3), eye: 0.62 * size, arm: 4.0, size });
  }
  pose() { Object.assign(this.figures[0].pose, { x: this.main.x, y: this.main.y, z: this.main.z, yaw: this.yaw, sq: 1 }); }
  step(dt, inp, env) {
    const b = this.main, p = this.figures[0].pose, mag = inp ? Math.hypot(inp.mx, inp.mz) : 0, moving = mag > 0.05, run = !!(inp && inp.dash);
    const top = run ? 3.6 : 1.9, before = Math.hypot(b.vx, b.vz);
    if (b.grounded) {
      const k = ease(moving ? 12 : 16, dt);
      b.vx += ((moving ? inp.mx * top : 0) - b.vx) * k; b.vz += ((moving ? inp.mz * top : 0) - b.vz) * k;
      if (inp && inp.jumpPressed) { b.vy = 6.6; b.grounded = false; b.support = null; this.sqV += 3; }
    } else {
      if (moving) { b.vx += (inp.mx * top - b.vx) * ease(3, dt); b.vz += (inp.mz * top - b.vz) * ease(3, dt); }
      if (inp && inp.jump && b.vy < 0) b.vy += G * 0.6 * dt;             // Space held on the way down: he flaps, and falls slower
    }
    move(b, dt, env);
    if (b.landed) {
      this.sqV -= b.landed * 0.5; this.flapT = 0.35;
      if (inp && (inp.jump || inp.jumpPressed)) { b.vy = 6.6; b.grounded = false; b.support = null; this.sqV += 3; }     // Space held: up again at once
    }
    const speed = Math.hypot(b.vx, b.vz), gain = (speed - before) / Math.max(dt, 1e-4);
    if (speed > 0.25) this.yaw += wrap(Math.atan2(b.vx, b.vz) - this.yaw) * ease(10, dt);
    else if (!inp) this.yaw += wrap(env.faceOf(b) - this.yaw) * ease(2.2, dt);
    // the waddle: he rolls from foot to foot as he goes
    if (b.grounded) this.phase += speed * dt * (run ? 5.0 : 6.4);
    const amt = clamp(speed / 1.4, 0, 1) * (b.grounded ? 1 : 0.15), sway = Math.sin(this.phase);
    // standing still he tilts his head to one side now and then
    this.idleNext -= dt;
    if (this.idleNext <= 0) { this.idleTilt = speed > 0.2 ? 0 : (this.alive.r() - 0.5) * 0.5; this.idleNext = 1.5 + this.alive.r() * 3.5; if (!inp && this.alive.r() < 0.35) this.flapT = 0.5; }
    if (speed > 0.2) this.idleTilt = 0;
    const rollT = sway * 0.19 * amt + this.idleTilt, pitchT = clamp(gain * 0.012, -0.14, 0.16) + (run ? 0.2 * amt : 0) + (b.grounded ? 0 : clamp(-b.vy * 0.02, -0.15, 0.2));
    this.roll += (rollT - this.roll) * ease(16, dt); this.pitch += (pitchT - this.pitch) * ease(9, dt);
    this.sqV += (300 * (1 - this.sq) - 14 * this.sqV) * dt;
    this.sq = clamp(this.sq + this.sqV * dt, 0.75, 1.2);
    // the flippers: flapping in the air, held back when he runs, a flutter now and then
    this.flapT -= dt;
    const flapping = !b.grounded || this.flapT > 0;
    this.flutter += dt * (flapping ? 34 : 0);
    const wantFlap = flapping ? 0.55 + 0.45 * Math.sin(this.flutter) : run ? 0.5 * amt : 0.05 + 0.04 * Math.sin(this.phase * 2);
    this.flap += (wantFlap - this.flap) * ease(flapping ? 40 : 10, dt);
    Object.assign(p, { x: b.x, y: b.y, z: b.z, yaw: this.yaw + Math.cos(this.phase) * 0.09 * amt, sq: this.sq, pitch: this.pitch, roll: this.roll,
      flapL: this.flap, flapR: this.flap, footL: Math.max(0, sway) * amt, footR: Math.max(0, -sway) * amt, bob: Math.abs(Math.cos(this.phase)) * 0.03 * amt * this.size });
    this.alive.step(dt, p, b, env, this.played);
  }
}

// ---- a beefcake: hops as a rigid egg, stands on heads, slides on its belly

const HOP = 3.7, HOP_SPEED = 2.9, LEAP = 7.7, BELLY = 6.9;

class Beefcake extends Character {
  constructor(id, name, { paint, size = 1, seed = 1, crop = 1, colors, belly = true }) {
    super(id, 'beefcake', name);
    this.add(new BeefcakeFigure(id, name, { paint, crop, colors, size, seed, belly }), new Body({ r: 0.5 * size, h: 1.02 * size, mass: 3 * size ** 3, perch: true }));
    Object.assign(this, { yaw: 0, pitch: 0, pitchV: 0, roll: 0, rollV: 0, sliding: false, wait: 0, alive: new Alive(seed), hopNext: 2 + rng(seed)() * 6,
      eye: 0.62 * size, arm: 4.4 * (0.6 + 0.4 * size), size });
  }
  pose() { Object.assign(this.figures[0].pose, { x: this.main.x, y: this.main.y, z: this.main.z, yaw: this.yaw, sq: 1 }); }
  step(dt, inp, env) {
    const b = this.main, p = this.figures[0].pose, mag = inp ? Math.hypot(inp.mx, inp.mz) : 0, moving = mag > 0.05, size = this.size;
    let speed = Math.hypot(b.vx, b.vz), tip = 0;
    this.wait -= dt;
    if (this.sliding) {
      // on its belly: fast, with little grip; it turns slowly, and goes quicker downhill
      if (b.grounded) {
        const e = 0.25, sx = (env.height(b.x + e, b.z) - env.height(b.x - e, b.z)) / (2 * e), sz = (env.height(b.x, b.z + e) - env.height(b.x, b.z - e)) / (2 * e);
        b.vx -= sx * G * 0.55 * dt; b.vz -= sz * G * 0.55 * dt;
        const drag = Math.exp(-0.5 * dt);
        b.vx *= drag; b.vz *= drag;
        if (moving && speed > 0.5) {
          const turn = clamp(wrap(Math.atan2(inp.mx, inp.mz) - Math.atan2(b.vx, b.vz)), -1.9 * dt, 1.9 * dt), c = Math.cos(turn), s = Math.sin(turn);
          [b.vx, b.vz] = [b.vx * c + b.vz * s, -b.vx * s + b.vz * c];
        }
      }
      speed = Math.hypot(b.vx, b.vz);
      if (!inp || !inp.dash || speed < 0.9 || inp.jumpPressed) {         // up again, with a little hop
        this.sliding = false; this.pitchV -= 6;
        if (b.grounded) { b.vy = inp && inp.jumpPressed ? LEAP : 2.6; b.grounded = false; b.support = null; }
      }
      tip = 1.42;
    } else if (b.grounded) {
      const stop = Math.exp(-16 * dt);        // standing, it does not slide: an egg sits where it lands
      b.vx *= stop; b.vz *= stop;
      const dx = moving ? inp.mx / mag : Math.sin(this.yaw), dz = moving ? inp.mz / mag : Math.cos(this.yaw);
      if (inp && inp.dash && this.wait <= 0 && (moving || inp.dashPressed || speed > 0.5)) {
        this.sliding = true; this.wait = 0.4;
        const v = Math.max(speed, BELLY);
        b.vx = dx * v; b.vz = dz * v; b.support = null;
      } else if (inp && inp.jumpPressed) {
        b.vy = LEAP * Math.sqrt(size); b.grounded = false; b.support = null;
        if (moving) { b.vx = dx * 3.3 * mag; b.vz = dz * 3.3 * mag; }
        this.pitchV -= 2.5;
      } else if (moving && this.wait <= 0) {                             // it gets about by hopping, one hop after another
        b.vy = HOP * Math.sqrt(size); b.grounded = false; b.support = null;
        b.vx = dx * HOP_SPEED * mag * Math.sqrt(size); b.vz = dz * HOP_SPEED * mag * Math.sqrt(size);
      }
    } else if (moving) {
      b.vx += (inp.mx * HOP_SPEED - b.vx) * ease(1.2, dt); b.vz += (inp.mz * HOP_SPEED - b.vz) * ease(1.2, dt);
    }
    // left alone: a hop on the spot now and then (never from the top or the bottom of a tower)
    if (!inp && !this.sliding) {
      this.hopNext -= dt;
      if (this.hopNext <= 0) {
        this.hopNext = 3 + this.alive.r() * 7;
        if (b.grounded && !b.support && b.pressV < 0.01) { b.vy = 2.4 + this.alive.r() * 1.2; b.grounded = false; }
      }
    }
    b.perch = !this.sliding;
    move(b, dt, env);
    if (b.landed) {
      if (!this.sliding) {
        this.wait = Math.max(this.wait, 0.07);
        this.pitchV += clamp(b.landed * 0.5, 0, 4) * (speed > 0.5 ? 1 : 0.4);    // it rocks forward as it lands, then settles
        this.rollV += (this.alive.r() - 0.5) * b.landed * 0.5;
        if (inp && inp.dash && (moving || speed > 0.5)) { this.sliding = true; const v = Math.max(speed, BELLY); const a = Math.atan2(b.vx, b.vz); b.vx = Math.sin(a) * v; b.vz = Math.cos(a) * v; }
        else if (inp && (inp.jump || inp.jumpPressed)) { b.vy = LEAP * Math.sqrt(size); b.grounded = false; b.support = null; this.pitchV -= 2.5; }   // Space held: up again at once
      }
    }
    speed = Math.hypot(b.vx, b.vz);
    if (speed > 0.4) this.yaw += wrap(Math.atan2(b.vx, b.vz) - this.yaw) * ease(this.sliding ? 8 : 14, dt);
    else if (!inp && b.grounded) this.yaw += wrap(env.faceOf(b) - this.yaw) * ease(1.6, dt);
    if (!this.sliding && !b.grounded) tip = clamp(-b.vy * 0.028, -0.16, 0.16) * (speed > 0.5 ? 1 : 0.3);  // nose up going up, down coming down
    this.pitchV += (260 * (tip - this.pitch) - (this.sliding ? 22 : 7) * this.pitchV) * dt;
    this.pitch += this.pitchV * dt;
    this.rollV += (240 * ((this.sliding ? Math.sin(env.time * 9) * 0.07 : 0) - this.roll) - 6 * this.rollV) * dt;
    this.roll += this.rollV * dt;
    Object.assign(p, { x: b.x, y: b.y, z: b.z, yaw: this.yaw, sq: 1, pitch: this.pitch, roll: this.roll });
    this.alive.step(dt, p, b, env, this.played);
  }
}

// ---- a paper cutout: any movie's character, made from its own picture (worlds.py stand_for)
//
// The figure lifted off its picture with a white paper edge, on a card that always turns to face the camera, as a
// paper puppet in a toy theatre. A head and shoulders is held up on a wooden stick; a whole body stands on the ground.
// It hops as it goes, flips to face the way it walks, wobbles, and jumps with Space.

const CUT_KEYS = ['x', 'y', 'z', 'yaw', 'sq', 'roll', 'pitch', 'flip', 'lift'];
const STICK = new THREE.MeshStandardMaterial({ color: 0x9a6b3f, roughness: 0.8 });
const cutTextures = new Map();

function cutTexture(url) {
  if (!cutTextures.has(url)) {
    const tex = new THREE.TextureLoader().load(url);
    tex.colorSpace = THREE.SRGBColorSpace;
    tex.anisotropy = 4;
    cutTextures.set(url, tex);
  }
  return cutTextures.get(url);
}

class CutoutFigure extends Figure {
  constructor(id, name, { stand, height }) {
    super(id, 'cutout', name, CUT_KEYS);
    this.pose.flip = this.prev.flip = 1;
    // a head and shoulders is the top part of someone: the card is a little over half their height, on a stick
    const full = !!stand.full, cardH = full ? height : height * 0.56, cardW = cardH * stand.aspect, post = full ? 0 : height - cardH;
    this.turn = new THREE.Group();            // turned to the camera just before each picture is drawn
    this.shape = new THREE.Group();           // the hop, the squash, the wobble, from the foot of the stick up
    const front = new THREE.MeshStandardMaterial({ map: cutTexture(stand.url), alphaTest: 0.45, roughness: 0.85, side: THREE.FrontSide });
    // the back of the card is plain paper
    const back = new THREE.MeshStandardMaterial({ map: front.map, alphaTest: 0.45, color: 0xf3efe6, roughness: 0.95, side: THREE.BackSide });
    const geo = new THREE.PlaneGeometry(cardW, cardH);
    geo.translate(0, post + cardH / 2, 0);
    this.card = new THREE.Group();
    this.card.add(new THREE.Mesh(geo, front), new THREE.Mesh(geo, back));
    this.shape.add(this.card);
    if (!full) {
      const stick = new THREE.Mesh(new THREE.CylinderGeometry(0.018, 0.022, post + cardH * 0.3, 8), STICK);
      stick.position.set(0, (post + cardH * 0.3) / 2, -0.012);
      this.shape.add(stick);
    }
    this.turn.add(this.shape);
    this.group.add(this.turn);
    const self = this;
    this.card.children[0].onBeforeRender = (r, s, camera) => {
      const g = self.group.position;
      self.turn.rotation.y = Math.atan2(camera.position.x - g.x, camera.position.z - g.z);
    };
  }
  apply(p) {
    this.group.position.set(p.x, p.y + (p.lift || 0), p.z);
    this.card.scale.x = p.flip < 0 ? -1 : 1;
    const k = 1 / Math.sqrt(Math.max(0.05, p.sq));
    this.shape.scale.set(k, p.sq, 1);
    this.shape.rotation.set(p.pitch, 0, p.roll);
  }
}

class Cutout extends Character {
  constructor(id, name, { stand, size = 1.75, seed = 1 }) {
    super(id, 'cutout', name);
    const height = size;
    this.add(new CutoutFigure(id, name, { stand, height }), new Body({ r: clamp(0.16 + 0.12 * height, 0.22, 0.45), h: height, mass: 1.5 + height }));
    Object.assign(this, { yaw: 0, phase: 0, roll: 0, pitch: 0, sq: 1, sqV: 0, flip: 1, lift: 0, wob: 0, idleNext: 2, idleRoll: 0,
      alive: new Alive(seed + 11), eye: 0.85 * height, arm: 2.6 + 1.2 * height, size: height, tall: height });
  }
  pose() { Object.assign(this.figures[0].pose, { x: this.main.x, y: this.main.y, z: this.main.z, yaw: this.yaw, sq: 1, flip: this.flip }); }
  step(dt, inp, env) {
    const b = this.main, p = this.figures[0].pose, mag = inp ? Math.hypot(inp.mx, inp.mz) : 0, moving = mag > 0.05, run = !!(inp && inp.dash);
    const top = (run ? 4.2 : 2.1) * Math.sqrt(this.size / 1.4);
    if (b.grounded) {
      const k = ease(moving ? 10 : 14, dt);
      b.vx += ((moving ? inp.mx * top : 0) - b.vx) * k; b.vz += ((moving ? inp.mz * top : 0) - b.vz) * k;
      if (inp && inp.jumpPressed) { b.vy = 6.2; b.grounded = false; b.support = null; this.sqV += 3; }
    } else if (moving) { b.vx += (inp.mx * top - b.vx) * ease(3, dt); b.vz += (inp.mz * top - b.vz) * ease(3, dt); }
    move(b, dt, env);
    if (b.landed) this.sqV -= b.landed * 0.45;
    const speed = Math.hypot(b.vx, b.vz);
    if (speed > 0.25) this.yaw += wrap(Math.atan2(b.vx, b.vz) - this.yaw) * ease(10, dt);
    else if (!inp) this.yaw += wrap(env.faceOf(b) - this.yaw) * ease(2, dt);
    // which way it faces on the card: the way it goes, as the camera sees it (flipped only on a clear sideways move)
    const cam = env.camera;
    if (cam && speed > 0.5) {
      const tx = cam.position.z - b.z, tz = -(cam.position.x - b.x), side = (b.vx * tx + b.vz * tz) / (Math.hypot(tx, tz) || 1);
      if (Math.abs(side) > 0.35 * speed) this.flip = side > 0 ? 1 : -1;
    }
    // the hop: little bounces as it goes, a paper puppet walked along
    if (b.grounded) this.phase += speed * dt * (run ? 4.4 : 5.6);
    const amt = clamp(speed / 1.2, 0, 1) * (b.grounded ? 1 : 0);
    this.lift += ((b.grounded ? Math.abs(Math.sin(this.phase)) * 0.09 * amt * Math.sqrt(this.size) : 0) - this.lift) * ease(30, dt);
    this.idleNext -= dt;
    if (this.idleNext <= 0) { this.idleRoll = speed > 0.2 ? 0 : (this.alive.r() - 0.5) * 0.12; this.idleNext = 1.5 + this.alive.r() * 3; }
    if (speed > 0.2) this.idleRoll = 0;
    const rollT = Math.sin(this.phase) * 0.1 * amt + this.idleRoll, pitchT = (run ? 0.1 * amt : 0) + (b.grounded ? 0 : clamp(-b.vy * 0.015, -0.12, 0.12));
    this.roll += (rollT - this.roll) * ease(14, dt); this.pitch += (pitchT - this.pitch) * ease(9, dt);
    this.sqV += (260 * (1 - this.sq) - 13 * this.sqV) * dt;
    this.sq = clamp(this.sq + this.sqV * dt, 0.82, 1.15);
    Object.assign(p, { x: b.x, y: b.y, z: b.z, yaw: this.yaw, sq: this.sq, roll: this.roll, pitch: this.pitch, flip: this.flip, lift: this.lift });
  }
}

// ---------------------------------------------------------------- making them


export function makeCharacter(kind, id, name, paint, options = {}) {
  if (kind === 'wellington') return new Wellington(id, name, { paint, ...options });
  if (kind === 'huddle') return new Huddle(id, name, { paint, ...options });
  if (kind === 'randall') return new Randall(id, name, { paint, ...options });
  if (kind === 'cutout') return new Cutout(id, name, { ...options });
  if (kind === 'beefcake') {
    const [crop, colors] = COATS[(options.coat || 0) % COATS.length];
    return new Beefcake(id, name, { paint, crop, colors, ...options });
  }
  throw new Error('No such character: ' + kind);
}
