// play.js: playing a world. The keys, the camera, the steps of time, and the record of the last minute.
//
//   - Time moves in fixed steps, 60 a second, whatever the screen manages: the same keys give the same play on a
//     fast and on a slow computer. What is drawn stands between the last two steps, so it still looks smooth.
//   - Keys are read by where they sit on the keyboard (W A S D is the same place on every layout), and every held
//     key is let go when the window or the stage loses the keyboard, so nobody runs on by themselves.
//   - The camera hangs behind whoever is played, on an arm that swings round with the mouse or the arrow keys and
//     never goes under the ground. In a set (set.js: a world made from a movie's own picture) it stands where the film's
//     camera stood, as a cameraman would, and turns after whoever is played: from anywhere else a set is full of holes.
//   - Every step, where the camera is and how every character stands is written to a tape that holds the last
//     minute. "Save this play" hands that to the app as one file (worlds.py keeps it). Filming from such a file
//     is a later stage; nothing here films.
import * as THREE from 'three';
import { build, yawOfBearing, rad } from './world.js';
import { buildSet } from './set.js';
import { makeCharacter, loadPaint, collide } from './cast.js';

export const HZ = 60;
const STEP = 1 / HZ, MINUTE = 60 * HZ;
const STEER = ['KeyW', 'KeyA', 'KeyS', 'KeyD', 'ShiftLeft', 'ShiftRight', 'Space', 'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'];
const clamp = (v, a, b) => v < a ? a : v > b ? b : v;
const wrap = a => { a = (a + Math.PI) % (2 * Math.PI); return (a < 0 ? a + 2 * Math.PI : a) - Math.PI; };
const ease = (rate, dt) => 1 - Math.exp(-rate * dt);

// The tape: the last `length` steps of every number that is written to it.
class Tape {
  constructor(length) { this.length = length; this.rows = new Map(); this.head = 0; this.count = 0; }
  write(name, value) {
    let row = this.rows.get(name);
    if (!row) { row = new Float32Array(this.length); if (this.count) row.fill(value); this.rows.set(name, row); }
    row[this.head] = value;
  }
  next() { this.head = (this.head + 1) % this.length; this.count = Math.min(this.length, this.count + 1); }
  clear() { this.head = 0; this.count = 0; }
  // one row in the order it happened; a row that never changed comes back as its one number
  read(name, digits) {
    const row = this.rows.get(name), n = this.count, start = (this.head - n + this.length) % this.length, k = 10 ** digits;
    const out = new Array(n);
    let same = true;
    for (let i = 0; i < n; i++) {
      out[i] = Math.round(row[(start + i) % this.length] * k) / k;
      if (same && out[i] !== out[0]) same = false;
    }
    return same && n ? out[0] : out;
  }
}

// Who is in the world, and where. Without a movie: the four you can play and a small herd. From a paused movie:
// the characters of that shot stand in front of where the film's camera was, and the others wait behind it. In a set
// everybody comes into the picture when the shot has nobody in it who can be played.
// How tall a character lifted out of the set's picture is, in metres, from where its feet and head were in it.
function liftedHeight(at, stand) {
  const e = v => (0.5 - v) * Math.PI, far = Math.cos(e(at.v_feet)) * stand.eye / at.q;
  return clamp(far * (Math.tan(e(at.v_top)) - Math.tan(e(at.v_feet))), 0.3, 2.0);   // (a close-up can measure a giant: kept to a person's size)
}
function liftedSpot(at, stand) {       // where it stood: [x, z]
  const b = (at.u - 0.5) * 2 * Math.PI, far = Math.cos((0.5 - at.v_feet) * Math.PI) * stand.eye / at.q;
  return [Math.sin(b) * far, -Math.cos(b) * far];
}

function gather(data, paint, moment, stand = null, roster = null) {
  const cast = [], players = [], start = data.start || {}, places = start.places || {};
  const add = (kind, id, name, options, inShot) => {
    const c = makeCharacter(kind, id, name, paint, options);
    c.inShot = inShot;
    cast.push(c);
    return c;
  };
  const usual = [['wellington', 'wellington', 'A Wellington', {}], ['huddle', 'huddle', 'The huddle', {}],
                 ['randall', 'randall', 'Randall', {}], ['beefcake', 'beefcake', 'A beefcake', { coat: 0 }]];
  const shot = (roster || (moment && moment.cast) || []).filter(c => c.built), all = !(moment || roster) || (data.ground.kind === 'set' && !shot.length);
  let coat = 0;
  for (const c of shot) {
    // a movie's character takes the place of the usual one of its kind (and keeps its own name and size)
    const id = 'movie-' + c.id, options = c.built === 'beefcake' ? { size: c.size || 1, coat: coat++, seed: 3 + coat }
      : c.built === 'cutout' ? { stand: c.stand, size: c.stand && c.stand.at && stand ? liftedHeight(c.stand.at, stand) : c.size || 1.75, seed: 7 + players.length } : {};
    players.push({ id, name: c.name, kind: c.built, inShot: true, at: c.stand && c.stand.at, character: add(c.built, id, c.name, options, true) });
  }
  for (const [kind, id, name, options] of usual) {
    if (players.some(p => p.kind === kind)) continue;
    if (shot.some(c => c.built === 'cutout') && ((moment && moment.shot) || roster)) continue;   // the movie's own people are here: the usual four stay home
    players.push({ id, name, kind, inShot: all, character: add(kind, id, name, kind === 'beefcake' ? { coat: coat++ } : options, all) });
  }
  const herd = [], ownPeople = !!(((moment && moment.shot) || roster) && shot.some(c => c.built === 'cutout'));
  (ownPeople ? [] : start.herd || []).forEach((h, i) => {     // (another movie's people came: this world's herd stays home)
    const column = [];
    for (let k = 0; k < (h.tower || 1); k++) {
      const size = k ? 1 - 0.13 * k : 1;     // smaller ones higher up, as in the film's towers
      column.push(add('beefcake', `herd-${i + 1}${k ? '-' + (k + 1) : ''}`, 'One of the herd', { coat: 1 + coat++, seed: 20 + i * 3 + k, size, belly: k > 0 || i % 2 === 0 }, true));
    }
    herd.push({ at: h.at, column });
  });
  return { cast, players, herd, places, shot };
}

export async function start({ canvas, stage, data, moment = null, roster = null, onEvent = () => {} }) {
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, powerPreference: 'high-performance' });
  renderer.toneMapping = THREE.NoToneMapping;       // the film's colours are neon: keep them as bright as they are
  const world = data.ground.kind === 'set' ? await buildSet(data, renderer) : build(data, renderer);
  const stand = world.stand || null, view = data.camera || {};
  const paint = await loadPaint();
  const { cast, players, herd, places, shot } = gather(data, paint, moment, stand, roster);
  for (const c of cast) for (const f of c.figures) world.scene.add(f.group);
  const bodies = cast.flatMap(c => c.bodies);
  const tall = moment && moment.movie && moment.movie.shape === 'tall';
  const camera = new THREE.PerspectiveCamera(40, 832 / 480, 0.08, 1500);
  const tape = new Tape(MINUTE);

  let active = null, time = 0, steps = 0, playing = false, moved = false, events = [];
  const env = { height: world.height, limit: world.limit, time: 0, played: null, camera,
    // which way someone who is not being played turns: toward whoever is, when that one is near (in a set they look at
    // the camera until somebody is steered, as they would in the film)
    faceOf(b) {
      const p = env.played, yaw = b.owner.yaw || 0;
      if (stand && !moved) return Math.atan2(-b.x, -b.z);
      if (!p || p === b || p.owner === b.owner) return yaw;
      const dx = p.x - b.x, dz = p.z - b.z, d = Math.hypot(dx, dz);
      return d > 0.8 && d < 8 ? Math.atan2(dx, dz) : yaw;
    } };

  // ---------------------------------------------------------------- where everyone starts

  const film = data.film || {}, facing = stand ? stand.turn : data.start.facing || 0;
  const forward = new THREE.Vector3(Math.sin(rad(facing)), 0, -Math.cos(rad(facing))), right = new THREE.Vector3(-forward.z, 0, forward.x);
  const spot = (side, ahead) => [right.x * side + forward.x * ahead, right.z * side + forward.z * ahead];
  const filmCamera = () => {          // where the film's camera stands for this world's wide shots, and how it looks
    const [x, z] = spot(0, -(film.back || 6.4));
    const pos = new THREE.Vector3(x, world.height(x, z) + (film.height || 0.6), z);
    const look = pos.clone().add(forward).setY(pos.y + Math.tan(rad(film.tilt_up || 0)));
    const m = new THREE.Matrix4().lookAt(pos, look, new THREE.Vector3(0, 1, 0));
    return { pos, quat: new THREE.Quaternion().setFromRotationMatrix(m) };
  };

  // In a set: where a spot is in the film's own view, across and up from its middle (-1 to 1 is inside the picture)
  function onFilm(x, y, z) {
    const a = rad(stand.turn), p = rad(stand.tilt), ty = Math.tan(rad(camera.fov) / 2);
    const out = x * Math.sin(a) - z * Math.cos(a), side = x * Math.cos(a) + z * Math.sin(a), up = y - stand.eye;
    const ahead = out * Math.cos(p) + up * Math.sin(p);
    return ahead > 0.01 ? [side / ahead / ty / camera.aspect, (up * Math.cos(p) - out * Math.sin(p)) / ahead / ty] : [9, 9];
  }

  // In a set: whoever is in the picture stands low in it, side by side, and the others stand behind the camera.
  function arrangeInSet() {
    const taken = [], inView = players.filter(p => p.inShot), others = players.filter(p => !p.inShot);
    const put = (p, wish) => {
      // (the huddle needs the most: its six spread out as they land)
      const room = p.kind === 'huddle' ? 1.2 : p.character.main.r + 0.25, [x, z] = world.spot(wish, taken, room, p.character.main.h);
      taken.push([x, z, room]);
      p.character.place(x, z, Math.atan2(-x, -z), env);             // looking at the camera
    };
    // near the camera, about as far from it as a person talks to another, but with their feet in the picture: a film
    // camera that looks up sees no ground nearby
    const wide = Math.min(0.68, 0.23 * inView.length);
    for (const p of inView.filter(p => p.at)) {      // lifted out of the picture: back where it stood
      const [tx, tz] = liftedSpot(p.at, stand);
      put(p, (x, y, z) => Math.hypot(x - tx, z - tz) * 3);
    }
    inView.filter(p => !p.at).forEach((p, i, rest) => {
      const across = rest.length < 2 ? -0.2 : (i / (rest.length - 1) * 2 - 1) * wide, far = stand.eye * (3.4 + (i % 2) * 0.9);
      put(p, (x, y, z) => {
        const [u, v] = onFilm(x, y, z), out = Math.max(0, Math.abs(u) - 0.85) + Math.max(0, -0.86 - v) + Math.max(0, v - 0.6);
        return (out ? 30 + out * 60 : 0) + Math.abs(u - across) * 7 + Math.abs(Math.hypot(x, z) - far) / stand.eye * 1.2;
      });
    });
    others.forEach((p, i) => {
      const a = rad(stand.turn + 180 + (i - (others.length - 1) / 2) * 26), d = stand.eye * 3.4, wx = Math.sin(a) * d, wz = -Math.cos(a) * d;
      put(p, (x, y, z) => Math.hypot(x - wx, z - wz));
    });
  }

  function arrange() {
    if (stand) arrangeInSet();
    else arrangeInWorld();
    if (world.settle) for (const b of bodies) world.settle(b);
  }

  function arrangeInWorld() {
    const toCamera = yawOfBearing(facing + 180);
    if (moment) {
      const inShot = players.filter(p => p.inShot), others = players.filter(p => !p.inShot);
      inShot.forEach((p, i) => {
        const found = moment.found_places && moment.found_places[p.id];
        const [x, z] = found ? spot(found[0], found[1]) : spot((i - (inShot.length - 1) / 2) * 2.3, (i % 2) * 0.9 - 0.3);
        p.character.place(x, z, toCamera + (i - (inShot.length - 1) / 2) * 0.25, env);
      });
      others.forEach((p, i) => {      // waiting behind the film's camera, out of the picture
        const [x, z] = spot((i - (others.length - 1) / 2) * 2.6, -(film.back || 6.4) - 4.5 - (i % 2) * 1.3);
        p.character.place(x, z, yawOfBearing(facing), env);
      });
    } else {
      for (const p of players) {
        const [x, z, bearing] = places[p.kind] || [0, 0, 180];
        p.character.place(x, z, yawOfBearing(bearing), env);
      }
    }
    for (const h of herd) {
      let below = null;
      for (const c of h.column) {
        c.place(h.at[0], h.at[1], yawOfBearing(h.at[2] === undefined ? 180 : h.at[2]) + (below ? (c.alive.r() - 0.5) * 0.5 : 0), env);
        if (below) { c.main.y = below.main.top; c.main.support = below.main; c.settle(env); }
        below = c;
      }
    }
  }

  // ---------------------------------------------------------------- the keys and the mouse

  const keys = new Set(), pressed = new Set(), look = { dx: 0, dy: 0, drag: null };
  let jumpAsked = 0;
  const letGo = () => { keys.clear(); pressed.clear(); look.drag = null; jumpAsked = 0; };
  stage.addEventListener('keydown', e => {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (STEER.includes(e.code)) {
      e.preventDefault();
      if (!e.repeat) { keys.add(e.code); pressed.add(e.code); }
    } else if (/^Digit[1-9]$/.test(e.code) && players[+e.code.slice(5) - 1]) { e.preventDefault(); api.playAs(players[+e.code.slice(5) - 1].id); }
    else if (e.code === 'Tab' && !e.shiftKey && playing) { e.preventDefault(); api.playAs(players[(players.indexOf(activePlayer()) + 1) % players.length].id); }
    else if (e.code === 'KeyR') api.restart();
  });
  stage.addEventListener('keyup', e => keys.delete(e.code));
  stage.addEventListener('focus', () => { playing = true; onEvent({ type: 'playing', playing }); });
  stage.addEventListener('blur', () => { playing = false; letGo(); onEvent({ type: 'playing', playing }); });
  window.addEventListener('blur', letGo);
  document.addEventListener('visibilitychange', letGo);
  stage.addEventListener('pointerdown', e => { if (e.button === 0) { look.drag = [e.clientX, e.clientY]; stage.setPointerCapture(e.pointerId); } });
  stage.addEventListener('pointermove', e => {
    if (!look.drag) return;
    look.dx += e.clientX - look.drag[0]; look.dy += e.clientY - look.drag[1];
    look.drag = [e.clientX, e.clientY];
  });
  for (const type of ['pointerup', 'pointercancel']) stage.addEventListener(type, () => { look.drag = null; });

  function readKeys() {
    const ahead = (keys.has('KeyW') ? 1 : 0) - (keys.has('KeyS') ? 1 : 0), side = (keys.has('KeyD') ? 1 : 0) - (keys.has('KeyA') ? 1 : 0);
    const s = Math.sin(rig.yaw), c = Math.cos(rig.yaw);       // the camera looks along (-s, -c); its right is (c, -s)
    let mx = side * c - ahead * s, mz = -side * s - ahead * c;
    const l = Math.hypot(mx, mz);
    if (l > 1) { mx /= l; mz /= l; }
    const shift = k => k.has('ShiftLeft') || k.has('ShiftRight');
    // a press of Space counts for a quarter of a second: pressed just before landing, it still makes the jump
    if (pressed.has('Space')) jumpAsked = 15;
    const inp = { mx, mz, dash: shift(keys), dashPressed: shift(pressed), jump: keys.has('Space'), jumpPressed: jumpAsked > 0 };
    if (jumpAsked > 0) jumpAsked--;
    return inp;
  }

  // ---------------------------------------------------------------- the camera, on its arm

  const rig = { yaw: 0, pitch: rad(view.pitch === undefined ? 8 : view.pitch), dist: 4, hands: 0, target: new THREE.Vector3(),
    pos: new THREE.Vector3(), quat: new THREE.Quaternion(), prevPos: new THREE.Vector3(), prevQuat: new THREE.Quaternion(),
    lookTo: null,        // the tilt it is on its way to, after a change of who is played (each one has a tilt that suits its size)
    from: null,          // from: {pos, quat, t, seconds, held}: coming from where the film's camera stood
    // (in a set) tilt is up; home: the tilt it likes best; mine: the player put it there; find: seconds left to look for who is played now
    tilt: 0, home: 0, mine: false, turnV: 0, tiltV: 0, find: 0 };
  const looker = new THREE.Matrix4(), aim = new THREE.Vector3(), UP = new THREE.Vector3(0, 1, 0), turned = new THREE.Euler(0, 0, 0, 'YXZ');
  const LIFT = Math.tan(rad(view.lift === undefined ? 7 : view.lift));

  // Degrees the picture takes in, top to bottom. In a set it is the film camera's own lens, with the film's picture
  // laid over the stage as the page lays it there: it fills the stage, and what sticks out at the sides or the top is
  // cut. So the first view is that very picture, whatever the shape of the window. A tall or a square film's picture would
  // be cut to a strip that way: there the stage takes in as much as a wide picture through the same lens would, the film's
  // picture in its middle and the rest of the place beside it.
  function lens(aspect) {
    if (!stand) return (view.fov || 40) * (tall ? 1.5 : 1);
    const cut = ([x, y], a) => a <= x / y ? [y * a, y] : [x, x / a], t = Math.tan(rad(stand.lens) / 2);
    let half = [t, t / stand.shape];
    if (stand.shape < aspect * 0.8) return 2 * Math.atan(Math.hypot(...half) / Math.hypot(aspect, 1)) * 180 / Math.PI;
    if (moment && moment.movie.aspect) half = cut(half, moment.movie.aspect);
    return 2 * Math.atan(cut(half, aspect)[1]) * 180 / Math.PI;
  }

  // The camera of a set: it stands, and turns after whoever is played when they get near the edge of the picture. Until
  // somebody moves, or the player turns it, it holds the film's own view.
  function standStep(dt, snap) {
    const c = active.character, b = c.main, tallness = rad(camera.fov), half = Math.atan(Math.tan(tallness / 2) * camera.aspect);
    const turn = (keys.has('ArrowLeft') ? 1 : 0) - (keys.has('ArrowRight') ? 1 : 0), tilt = (keys.has('ArrowUp') ? 1 : 0) - (keys.has('ArrowDown') ? 1 : 0);
    const pixel = 2 * Math.tan(tallness / 2) / (stage.clientHeight || 480);       // dragging takes hold of the picture and pulls it along
    if (turn || tilt || look.dx || look.dy) { rig.hands = 2.5; rig.find = 0; }
    rig.yaw += turn * 1.4 * dt + look.dx * pixel;
    if (tilt || look.dy) { rig.tilt += tilt * 0.9 * dt + look.dy * pixel; rig.home = rig.tilt; rig.mine = true; }
    look.dx = look.dy = 0;
    rig.hands -= dt; rig.find -= dt;
    let wantTurn = 0, wantTilt = 0;
    if ((Math.hypot(b.vx, b.vz) > 0.4 || rig.find > 0) && rig.hands <= 0) {
      const off = wrap(Math.atan2(-b.x, -b.z) - rig.yaw), easy = half * 0.4, over = Math.abs(off) - easy;
      // the nearer to the edge of the picture, the quicker it comes after them
      if (over > 0) wantTurn = Math.sign(off) * Math.min(4.2, over * 3.2 / Math.max(0.12, 1 - over / (half * 0.85 - easy)));
      const floor = world.height(b.x, b.z), y = floor + 0.3 * (b.y - floor) - stand.eye, d = Math.max(0.5, Math.hypot(b.x, b.z));
      const least = Math.atan2(y + (c.tall || b.h), d) - tallness * 0.3, most = Math.atan2(y, d) + tallness * 0.34;
      // the film's tilt belongs to the film's view (it may look up at a planet): turned away from that, it looks level
      const away = clamp((Math.abs(wrap(rig.yaw + rad(stand.turn))) - half * 0.5) / (half * 1.2), 0, 1);
      const best = rig.mine ? rig.home : rig.home + (Math.min(rig.home, rad(1.5)) - rig.home) * away * away * (3 - 2 * away);
      wantTilt = clamp(((least > most ? (least + most) / 2 : clamp(best, least, most)) - rig.tilt) * 3, -2, 2);
    }
    rig.turnV += (wantTurn - rig.turnV) * ease(11, dt); rig.tiltV += (wantTilt - rig.tiltV) * ease(8, dt);
    if (snap) rig.turnV = rig.tiltV = 0;
    rig.yaw += rig.turnV * dt;
    rig.tilt = clamp(rig.tilt + rig.tiltV * dt, rad(-70) + tallness / 2, rad(78) - tallness / 2);
    rig.prevPos.copy(rig.pos); rig.prevQuat.copy(rig.quat);
    rig.pos.set(0, stand.eye, 0);
    rig.quat.setFromEuler(turned.set(rig.tilt, rig.yaw, 0));
    if (snap) { rig.prevPos.copy(rig.pos); rig.prevQuat.copy(rig.quat); }
  }

  function rigStep(dt, snap = false) {
    if (stand) return standStep(dt, snap);
    const c = active.character, b = c.main;
    const turn = (keys.has('ArrowLeft') ? 1 : 0) - (keys.has('ArrowRight') ? 1 : 0), tilt = (keys.has('ArrowDown') ? 1 : 0) - (keys.has('ArrowUp') ? 1 : 0);
    if (turn || tilt || look.dx || look.dy) rig.hands = 2.5;      // seconds before the camera swings round by itself again
    rig.yaw += turn * 2.0 * dt - look.dx * 0.0052;
    rig.pitch = clamp(rig.pitch + tilt * 1.1 * dt + look.dy * 0.004, -0.14, 1.15);
    if (tilt || look.dy) rig.lookTo = null;                        // tilted by hand: it stays where it was put
    else if (rig.lookTo !== null) {
      rig.pitch += (rig.lookTo - rig.pitch) * (snap ? 1 : ease(4, dt));
      if (Math.abs(rig.lookTo - rig.pitch) < 0.002) rig.lookTo = null;
    }
    look.dx = look.dy = 0;
    rig.hands -= dt;
    const speed = Math.hypot(b.vx, b.vz);
    if (rig.hands <= 0 && speed > 0.8) {      // left alone, it comes round behind whoever is running ahead (not for a step to the side)
      const diff = wrap(Math.atan2(-b.vx, -b.vz) - rig.yaw);
      if (Math.abs(diff) < 1.2) rig.yaw += diff * ease(0.9, dt);
    }
    const floor = world.height(b.x, b.z);
    const ty = floor + c.eye + 0.5 * (b.y - floor);               // a hop moves the view less than it moves the hopper, and on
                                                                  // top of a tower the ones below stay in the picture
    const k = snap ? 1 : ease(14, dt), ky = snap ? 1 : ease(6, dt);
    rig.target.x += (b.x - rig.target.x) * k; rig.target.z += (b.z - rig.target.z) * k; rig.target.y += (ty - rig.target.y) * ky;
    rig.dist += ((rig.arm || c.arm) - rig.dist) * (snap ? 1 : ease(4, dt));
    const cp = Math.cos(rig.pitch), sp = Math.sin(rig.pitch);
    rig.prevPos.copy(rig.pos); rig.prevQuat.copy(rig.quat);
    rig.pos.set(rig.target.x + Math.sin(rig.yaw) * cp * rig.dist, rig.target.y + sp * rig.dist, rig.target.z + Math.cos(rig.yaw) * cp * rig.dist);
    rig.pos.y = Math.max(rig.pos.y, world.height(rig.pos.x, rig.pos.z) + 0.3);       // never under the ground
    aim.copy(rig.target); aim.y += rig.dist * LIFT;               // it looks over the head: whoever is played stands low in the picture, under a lot of sky
    rig.quat.setFromRotationMatrix(looker.lookAt(rig.pos, aim, UP));
    if (rig.from) {                                               // on the way from the film's camera to its own place
      const f = rig.from;
      if (!f.held) f.t += dt;
      let u = clamp(f.t / f.seconds, 0, 1);
      u = u * u * (3 - 2 * u);
      rig.pos.lerpVectors(f.pos, rig.pos, u);
      rig.quat.slerpQuaternions(f.quat, rig.quat, u);
      if (f.t >= f.seconds) rig.from = null;
    }
    if (snap) { rig.prevPos.copy(rig.pos); rig.prevQuat.copy(rig.quat); }
  }

  // ---------------------------------------------------------------- coming into a set

  // A set opens on the film's own picture with nobody in it but who is painted there. Then they drop in from above, one
  // after another. c.late: seconds until this one comes (0: it is here).
  const here = () => cast.some(c => c.late > 0) ? bodies.filter(b => !(b.owner.late > 0)) : bodies;
  function arrived(c) {
    if (!(c.late > 0)) return true;
    c.late -= STEP;
    if (c.late > 0) return false;
    c.late = 0;
    const b = c.main, top = stand.eye + Math.hypot(b.x, b.z) * Math.tan(Math.min(1.1, rad(stand.tilt) + rad(camera.fov) / 2)) + 0.4;
    const up = Math.max(1.5, top - b.y);
    for (const x of c.bodies) { x.y += up; x.grounded = false; x.support = null; }
    for (const f of c.figures) { f.pose.y += up; f.prev.y += up; }
    return true;
  }

  // ---------------------------------------------------------------- one step of time

  const edgeFrom = data.ground.soft_from + 5, edgeTo = data.ground.soft_to - 4;
  function softEdge() {       // no wall at the edge of the world: the grass ends, it gets dark, and you are turned back gently
    if (world.limit) { for (const b of bodies) world.limit(b); return; }       // (a set has walls: nobody is pushed through one)
    for (const b of bodies) {
      const d = Math.hypot(b.x, b.z);
      if (d <= edgeFrom) continue;
      const pull = (d - edgeFrom) * 4 * STEP;
      b.vx -= b.x / d * pull; b.vz -= b.z / d * pull;
      if (d > edgeTo) { b.x *= edgeTo / d; b.z *= edgeTo / d; }
    }
  }

  function record() {
    tape.write('cam.x', rig.pos.x); tape.write('cam.y', rig.pos.y); tape.write('cam.z', rig.pos.z);
    tape.write('cam.qx', rig.quat.x); tape.write('cam.qy', rig.quat.y); tape.write('cam.qz', rig.quat.z); tape.write('cam.qw', rig.quat.w);
    for (const c of cast) for (const f of c.figures) for (const key in f.pose) tape.write(f.id + '.' + key, f.pose[key]);
    tape.next();
  }

  function step() {
    time += STEP; steps++;
    env.time = time; env.played = active.character.main;
    const inp = playing ? readKeys() : null;
    if (inp && (inp.mx || inp.mz || inp.jump || inp.dash)) moved = true;
    for (const c of cast) c.keep();
    for (const c of cast) if (arrived(c)) c.step(STEP, c === active.character ? inp : null, env);
    collide(here());
    softEdge();
    // bumping moved some of them after they had said where they stand: say it again
    for (const c of cast) c.figures.forEach((f, i) => { const b = c.bodies[i]; f.pose.x = b.x; f.pose.y = b.y; f.pose.z = b.z; });
    rigStep(STEP);
    record();
    pressed.clear();
  }

  // ---------------------------------------------------------------- drawing, and how fast it goes

  const speed = { frames: [], quality: 0, since: 0, age: 0, slow: 0, fast: 0, raised: 0, lowered: [] };
  const QUALITY = [[2, 1], [1.5, 1], [1.25, 0.8], [1, 0.6], [1, 0.4]];     // [sharpness of the picture, share of the grass]
  function setQuality(n) {
    speed.quality = clamp(n, 0, QUALITY.length - 1);
    const [pixels, grass] = QUALITY[speed.quality];
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, pixels));
    world.setGrass(grass);
    resize();
  }
  function resize() {
    const w = stage.clientWidth || 832, h = stage.clientHeight || 480;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.fov = lens(camera.aspect);
    camera.updateProjectionMatrix();
  }
  new ResizeObserver(resize).observe(stage);

  function measure(dt) {
    const f = speed.frames;
    f.push(dt);
    if (f.length > 180) f.shift();
    speed.since += dt; speed.age += dt;
    if (speed.since > 2.5 && f.length >= 120 && document.visibilityState === 'visible') {
      speed.since = 0;
      const avg = f.reduce((a, b) => a + b, 0) / f.length;
      speed.slow = avg > 1 / 47 && avg < 0.25 ? speed.slow + 1 : 0;
      speed.fast = avg < 1 / 57 ? speed.fast + 1 : 0;
      if (speed.age < 6) speed.slow = 0;         // the first seconds go on painting the pictures of paint: not counted
      // too slow twice in a row (the graphics chip is busy with something else, or the window is big): draw less.
      // Fast for a good while after that: try drawing more again, but only twice, so it does not go back and forth.
      if (speed.slow >= 2 && speed.quality < QUALITY.length - 1) { speed.lowered.push(Math.round(1 / avg)); change(1); }
      else if (speed.fast >= 6 && speed.quality > 0 && speed.raised < 2) { speed.raised++; change(-1); }
    }
  }

  function change(by) {
    setQuality(speed.quality + by);
    speed.frames.length = 0; speed.slow = speed.fast = 0;
    onEvent({ type: 'quality', quality: speed.quality });
  }

  let last = performance.now(), acc = 0, raf = 0, drawn = 0, easy = false, shown = 0;
  function frame(now) {
    raf = requestAnimationFrame(frame);
    let dt = (now - last) / 1000;
    last = now;
    if (dt <= 0) return;
    measure(dt);
    acc += Math.min(dt, 0.25);         // after a pause (another tab in front), do not try to catch up
    let n = 0;
    while (acc >= STEP && n < 6) { step(); acc -= STEP; n++; }
    if (acc >= STEP) acc = 0;
    if (easy && !playing && now - shown < 240) return;     // a model is at work and nobody steers: leave the graphics chip to it
    shown = now;
    draw(acc / STEP);
  }
  function draw(alpha) {
    for (const c of cast) c.draw(alpha);
    camera.position.lerpVectors(rig.prevPos, rig.pos, alpha);
    camera.quaternion.slerpQuaternions(rig.prevQuat, rig.quat, alpha);
    // someone who is not played and stands right at the lens is left out of this picture, or one head would cover it all
    for (const c of cast) {
      for (let i = 0; i < c.figures.length; i++) {
        const g = c.figures[i].group, b = c.bodies[i];
        g.visible = !(c.late > 0) && (c === active.character
          || Math.hypot(camera.position.x - g.position.x, camera.position.y - (g.position.y + b.h * 0.5), camera.position.z - g.position.z) > b.r + 0.65);
      }
    }
    world.setBodies(here());
    world.update(time + alpha * STEP, camera, renderer.domElement.height / 600);
    renderer.render(world.scene, camera);
    drawn++;
  }

  // ---------------------------------------------------------------- what the page can ask for

  const activePlayer = () => active;
  const api = {
    hz: HZ, world, renderer, camera, cast,
    players: players.map(({ id, name, kind, inShot }) => ({ id, name, kind, inShot })),
    get active() { return active.id; },
    get playing() { return playing; },
    playAs(id) {
      const p = players.find(x => x.id === id);
      if (!p || p === active) return;
      if (active) active.character.played = false;
      active = p;
      p.character.played = true;
      events.push({ step: steps, what: 'play as', who: p.id });
      rig.hands = 0; rig.find = 1.6;
      rig.lookTo = rad(p.character.look ?? view.pitch ?? 8);
      onEvent({ type: 'player', id: p.id, name: p.name });
    },
    // everyone back where they started, and the tape empty
    restart(keepCamera = false) {
      moved = false;
      letGo();
      arrange();
      tape.clear(); events = []; steps = 0;
      for (const c of cast) c.late = 0;
      if (!keepCamera) {
        rig.yaw = -rad(facing); rig.hands = rig.find = 0;
        if (stand) { rig.tilt = rig.home = rad(stand.tilt); rig.mine = false; }
        else rig.lookTo = rad(active.character.look ?? view.pitch ?? 8);
        rigStep(STEP, true);
      }
      onEvent({ type: 'restart' });
    },
    // open on the film's own view of the place, and hold it there until go()
    fromFilm(seconds = 2.6) {
      if (stand) {               // in a set that view is the picture itself, and nobody is in it yet
        rig.yaw = -rad(facing); rig.tilt = rig.home = rad(stand.tilt); rig.hands = rig.find = 0; rig.mine = false;
        for (const p of players) if (p.inShot) p.character.late = Infinity;
        rigStep(STEP, true);
        draw(1);
        return;
      }
      const f = filmCamera();
      rig.from = { pos: f.pos, quat: f.quat, t: 0, seconds, held: true };
      rigStep(STEP, true);
    },
    go() {
      if (rig.from) rig.from.held = false;
      if (!stand) return;
      const coming = players.filter(p => p.inShot).sort((a, b) => (b === active) - (a === active));
      coming.forEach((p, i) => { p.character.late = 0.1 + i * 0.32; });
      tape.clear(); events = []; steps = 0;
    },
    seconds: () => tape.count / HZ,
    // the last minute as one thing to save: the camera and every figure, a row of numbers for each
    play() {
      const n = tape.count;
      if (!n) return null;
      const cam = {};
      for (const k of ['x', 'y', 'z']) cam[k] = tape.read('cam.' + k, 3);
      for (const k of ['qx', 'qy', 'qz', 'qw']) cam[k] = tape.read('cam.' + k, 5);
      cam.fov = Math.round(camera.fov * 1000) / 1000;
      const from = steps - n;
      return {
        world: data.id, hz: HZ, steps: n, seconds: Math.round(n / HZ * 100) / 100, who: active.name,
        notes: 'Step k is k/hz seconds in. Metres; x right, y up, z toward the first view. The camera: where it is (x y z) and how it is turned (a quaternion, qx qy qz qw); fov is degrees, top to bottom. Each body: its pose, one row for each number, or one number when it never changed. yaw is the turn about the upright axis, pitch the tip forward, roll the lean to the side, all in radians; sq is how tall it is squashed or stretched (1 is as built) and st how long.',
        movie: moment ? { id: moment.movie.id, name: moment.movie.name, at: moment.at, shot: moment.shot && moment.shot.number } : null,
        camera: cam,
        bodies: cast.flatMap(c => c.figures.map((f, i) => ({
          id: f.id, kind: f.kind, name: f.name, character: c.id, size: c.size || 1, color: f.color || null,
          radius: c.bodies[i].r, height: c.bodies[i].h,
          cols: Object.fromEntries(Object.keys(f.pose).map(k => [k, tape.read(f.id + '.' + k, k === 'x' || k === 'y' || k === 'z' ? 3 : k === 'lx' || k === 'ly' || k === 'blink' ? 2 : 4)])),
        }))),
        events: events.filter(e => e.step >= from).map(e => ({ ...e, step: e.step - from })),
      };
    },
    // how fast it is going, measured over the last frames
    stats() {
      const f = speed.frames.slice(-120), sum = f.reduce((a, b) => a + b, 0), info = renderer.info.render;
      return { fps: f.length ? Math.round(f.length / sum * 10) / 10 : 0, slowest_ms: f.length ? Math.round(Math.max(...f) * 1000) : 0,
        frames: drawn, steps, easy: easy && !playing, quality: speed.quality, lowered_at_fps: speed.lowered.slice(), pixels: renderer.getPixelRatio(),
        size: [renderer.domElement.width, renderer.domElement.height], triangles: info.triangles, calls: info.calls,
        blades: world.grass.reduce((n, m) => n + m.geometry.instanceCount, 0), bodies: bodies.length };
    },
    setQuality,
    easy(on) { easy = !!on; },
    // where everyone is (for looking at a play from outside)
    where() {
      return Object.fromEntries(cast.map(c => [c.id, { x: +c.main.x.toFixed(3), y: +c.main.y.toFixed(3), z: +c.main.z.toFixed(3),
        grounded: c.main.grounded, on: c.main.support ? c.main.support.owner.id : null, speed: +Math.hypot(c.main.vx, c.main.vz).toFixed(2) }]));
    },
    // hold keys for a while, as fingers would (for trying the page without a keyboard): real key events on the stage
    hold(codes, seconds) {
      stage.focus();
      for (const code of codes) stage.dispatchEvent(new KeyboardEvent('keydown', { code, bubbles: true, cancelable: true }));
      return new Promise(done => setTimeout(() => {
        for (const code of codes) stage.dispatchEvent(new KeyboardEvent('keyup', { code, bubbles: true, cancelable: true }));
        done(api.where()[active.character.id]);
      }, seconds * 1000));
    },
    turn(yaw, pitch, arm) {
      if (yaw !== undefined) rig.yaw = yaw;
      if (pitch !== undefined) { rig.pitch = rig.tilt = rig.home = pitch; rig.lookTo = null; rig.mine = true; }
      rig.arm = arm || 0; rig.hands = 1e9; rig.find = 0;
    },
    facing: () => active.character.yaw,
    // go on for this many seconds at once, with these keys held down, and draw the end of it: the same steps as
    // live play, without waiting for the screen (for the check, and for a later stage that films a play)
    advance(seconds, codes = []) {
      const was = playing;
      playing = true;
      for (const code of codes) { keys.add(code); pressed.add(code); }
      for (let i = 0, n = Math.round(seconds * HZ); i < n; i++) step();
      for (const code of codes) keys.delete(code);
      playing = was;
      acc = 0;
      draw(1);
      return api.where()[active.character.id];
    },
    stop() { cancelAnimationFrame(raf); },
  };

  setQuality(0);
  api.playAs(((shot.length && players.find(p => p.inShot)) || players.find(p => p.kind === 'beefcake')).id);
  api.restart();
  events = [];
  draw(1);
  raf = requestAnimationFrame(frame);
  return api;
}
