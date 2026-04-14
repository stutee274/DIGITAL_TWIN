/* ═══════════════════════════════════════════════════════════════════════
   scene.js — Three.js scene: load lab_room.glb + sensor spheres
   ═══════════════════════════════════════════════════════════════════════ */

import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { GLTFLoader }    from 'three/addons/loaders/GLTFLoader.js';

// ── GLOBALS ──────────────────────────────────────────────────────────
let scene, camera, renderer, controls;
let labModel = null;
const sensorSpheres = {};          // name → mesh
const clock = new THREE.Clock();
let frameCount = 0, lastFpsTime = 0;

// ── INIT ─────────────────────────────────────────────────────────────
function init() {
  const canvas = document.getElementById('three-canvas');

  // Renderer
  renderer = new THREE.WebGLRenderer({
    canvas,
    antialias: true,
    alpha: false,
  });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  renderer.setSize(canvas.clientWidth, canvas.clientHeight);
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.2;
  renderer.outputColorSpace = THREE.SRGBColorSpace;

  // Scene
  scene = new THREE.Scene();
  scene.background = new THREE.Color(0x0b0e17);
  scene.fog = new THREE.FogExp2(0x0b0e17, 0.015);

  // Camera
  camera = new THREE.PerspectiveCamera(
    50,
    canvas.clientWidth / canvas.clientHeight,
    0.1,
    1000
  );
  camera.position.set(5, 4, 8);

  // Controls
  controls = new OrbitControls(camera, canvas);
  controls.enableDamping = true;
  controls.dampingFactor = 0.08;
  controls.minDistance = 2;
  controls.maxDistance = 30;
  controls.target.set(0, 1, 0);
  controls.maxPolarAngle = Math.PI * 0.85;

  // ── Lighting ───────────────────────────────────────────────────────
  // Ambient
  const ambient = new THREE.AmbientLight(0x6688cc, 0.5);
  scene.add(ambient);

  // Main directional (sun-like)
  const sun = new THREE.DirectionalLight(0xfff4e0, 1.2);
  sun.position.set(5, 10, 5);
  sun.castShadow = false;
  scene.add(sun);

  // Fill light (cool tone from opposite side)
  const fill = new THREE.DirectionalLight(0x88aaff, 0.4);
  fill.position.set(-5, 3, -3);
  scene.add(fill);

  // Rim/back light
  const rim = new THREE.PointLight(0x38bdf8, 0.6, 20);
  rim.position.set(0, 5, -5);
  scene.add(rim);

  // Ground plane (grid)
  const gridHelper = new THREE.GridHelper(20, 40, 0x1a2744, 0x111827);
  gridHelper.position.y = -0.01;
  scene.add(gridHelper);

  // ── Load GLB Model ─────────────────────────────────────────────────
  loadLabModel();

  // ── Create sensor indicator spheres ────────────────────────────────
  createSensorSpheres();

  // ── Resize handler ─────────────────────────────────────────────────
  window.addEventListener('resize', onResize);
  onResize();

  // ── Start render loop ──────────────────────────────────────────────
  animate();
}

// ── LOAD GLB ─────────────────────────────────────────────────────────
function loadLabModel() {
  const loader = new GLTFLoader();
  const statusEl = document.getElementById('model-status');
  statusEl.textContent = 'Loading lab_room.glb...';

  loader.load(
    'models/lab_room.glb',

    // onLoad
    (gltf) => {
      labModel = gltf.scene;

      // Auto-scale to fit viewport
      const box = new THREE.Box3().setFromObject(labModel);
      const size = box.getSize(new THREE.Vector3());
      const maxDim = Math.max(size.x, size.y, size.z);
      const scale = 5 / maxDim;
      labModel.scale.setScalar(scale);

      // Center the model
      const center = box.getCenter(new THREE.Vector3());
      labModel.position.sub(center.multiplyScalar(scale));
      labModel.position.y += size.y * scale * 0.5;

      // Enhance materials
      labModel.traverse((child) => {
        if (child.isMesh) {
          child.castShadow = true;
          child.receiveShadow = true;

          // Log named objects (ESP32, DHT11, GasSensor)
          if (child.name) {
            console.log('  3D Object:', child.name);
          }
        }
      });

      scene.add(labModel);
      controls.target.copy(labModel.position);
      controls.target.y += 1;

      statusEl.textContent = 'lab_room.glb loaded';
      console.log('GLB model loaded successfully');

      // Position sensor spheres near known objects
      positionSpheresOnModel(gltf.scene);
    },

    // onProgress
    (xhr) => {
      if (xhr.total > 0) {
        const pct = Math.round((xhr.loaded / xhr.total) * 100);
        statusEl.textContent = `Loading model... ${pct}%`;
      }
    },

    // onError
    (err) => {
      console.error('GLB load error:', err);
      statusEl.textContent = 'Model load failed — check models/lab_room.glb';
    }
  );
}

// ── SENSOR SPHERES ───────────────────────────────────────────────────
function createSensorSpheres() {
  const sensors = [
    { name: 'ESP32',     color: 0x38bdf8, pos: [1, 2.5, 0]  },
    { name: 'DHT11',     color: 0x34d399, pos: [-1, 2.5, 1] },
    { name: 'GasSensor', color: 0xfbbf24, pos: [0, 2.5, -1] },
    { name: 'PM_Sensor', color: 0xf87171, pos: [1.5, 2.5, 1.5] },
  ];

  sensors.forEach((s) => {
    // Sphere
    const geo = new THREE.SphereGeometry(0.12, 24, 24);
    const mat = new THREE.MeshStandardMaterial({
      color: s.color,
      emissive: s.color,
      emissiveIntensity: 0.6,
      metalness: 0.3,
      roughness: 0.4,
    });
    const mesh = new THREE.Mesh(geo, mat);
    mesh.position.set(...s.pos);
    mesh.name = 'sensor_' + s.name;
    scene.add(mesh);

    // Glow ring
    const ringGeo = new THREE.RingGeometry(0.18, 0.24, 32);
    const ringMat = new THREE.MeshBasicMaterial({
      color: s.color,
      transparent: true,
      opacity: 0.3,
      side: THREE.DoubleSide,
    });
    const ring = new THREE.Mesh(ringGeo, ringMat);
    ring.position.copy(mesh.position);
    ring.rotation.x = -Math.PI / 2;
    ring.name = 'ring_' + s.name;
    scene.add(ring);

    // Point light for glow
    const light = new THREE.PointLight(s.color, 0.3, 3);
    light.position.copy(mesh.position);
    scene.add(light);

    sensorSpheres[s.name] = { mesh, ring, light, baseColor: s.color };
  });
}

function positionSpheresOnModel(modelScene) {
  // If GLB has named objects (ESP32, DHT11, etc.), move spheres to them
  const nameMap = {
    'ESP32':     'ESP32',
    'DHT11':     'DHT11',
    'DHT':       'DHT11',
    'Gas':       'GasSensor',
    'MQ':        'GasSensor',
    'PM':        'PM_Sensor',
    'DSM':       'PM_Sensor',
  };

  modelScene.traverse((child) => {
    if (!child.name) return;
    for (const [key, sensorName] of Object.entries(nameMap)) {
      if (child.name.toLowerCase().includes(key.toLowerCase())) {
        const worldPos = new THREE.Vector3();
        child.getWorldPosition(worldPos);
        if (sensorSpheres[sensorName]) {
          const sph = sensorSpheres[sensorName];
          sph.mesh.position.copy(worldPos).add(new THREE.Vector3(0, 0.3, 0));
          sph.ring.position.copy(sph.mesh.position);
          sph.light.position.copy(sph.mesh.position);
          console.log(`  Positioned ${sensorName} at ${child.name}`);
        }
      }
    }
  });
}

// ── UPDATE SENSOR COLORS (called from app.js) ───────────────────────
// AQI < 50 green, 50-100 yellow, 100-150 orange, 150+ red
window.updateSensorGlow = function (aqi) {
  let color;
  if (aqi <= 60)       color = new THREE.Color(0x34d399);  // green
  else if (aqi <= 100) color = new THREE.Color(0xfbbf24);  // yellow
  else if (aqi <= 150) color = new THREE.Color(0xfb923c);  // orange
  else if (aqi <= 200) color = new THREE.Color(0xf87171);  // red
  else                 color = new THREE.Color(0x8b0000);  // dark red

  Object.values(sensorSpheres).forEach((s) => {
    s.mesh.material.emissive.copy(color);
    s.mesh.material.emissiveIntensity = 0.4 + Math.min(aqi / 200, 1) * 0.8;
    s.light.color.copy(color);
    s.light.intensity = 0.2 + Math.min(aqi / 200, 1) * 0.6;
  });
};

// ── RESIZE ───────────────────────────────────────────────────────────
function onResize() {
  const viewport = document.getElementById('viewport');
  const w = viewport.clientWidth;
  const h = viewport.clientHeight;

  camera.aspect = w / h;
  camera.updateProjectionMatrix();
  renderer.setSize(w, h);
}

// ── ANIMATE ──────────────────────────────────────────────────────────
function animate() {
  requestAnimationFrame(animate);
  const dt = clock.getDelta();
  const t  = clock.getElapsedTime();

  controls.update();

  // Sphere hover animation (gentle float + pulse)
  Object.values(sensorSpheres).forEach((s, i) => {
    const baseY = s.mesh.position.y;
    s.mesh.position.y += Math.sin(t * 1.5 + i * 1.2) * 0.002;
    s.ring.rotation.z = t * 0.3 + i;
    s.ring.material.opacity = 0.2 + Math.sin(t * 2 + i) * 0.1;
  });

  renderer.render(scene, camera);

  // FPS counter
  frameCount++;
  if (t - lastFpsTime >= 1) {
    const fps = Math.round(frameCount / (t - lastFpsTime));
    const el = document.getElementById('fps-counter');
    if (el) el.textContent = fps + ' FPS';
    frameCount = 0;
    lastFpsTime = t;
  }
}

// ── START ────────────────────────────────────────────────────────────
init();
