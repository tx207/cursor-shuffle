// Materials and lighting for the website's cursor packs. Loaded by render.mjs.
import * as THREE from "three";

const material = (o) => new THREE.MeshPhysicalMaterial(o);
const PACKS = {
  chrome: [{ color: "#f2f5fb", metalness: 1, roughness: 0.04 }, { color: "#3d6bff", metalness: 1, roughness: 0.08 }],
  cherry: [{ color: "#f5003d", roughness: 0.1, clearcoat: 1, clearcoatRoughness: 0.02 }, { color: "#fff1f3", roughness: 0.12, clearcoat: 1 }],
  cobalt: [{ color: "#1f45ff", roughness: 0.42, clearcoat: 0.35, clearcoatRoughness: 0.35 }, { color: "#ff8a1f", roughness: 0.42, clearcoat: 0.35, clearcoatRoughness: 0.35 }],
  pearl: [{ color: "#efe6ff", metalness: 0.85, roughness: 0.12, iridescence: 1, iridescenceIOR: 2.1, iridescenceThicknessRange: [330, 330], clearcoat: 1 },
    { color: "#d9fff2", metalness: 0.85, roughness: 0.12, iridescence: 1, iridescenceIOR: 2, iridescenceThicknessRange: [520, 520], clearcoat: 1 }],
  gold: [{ color: "#ffb52e", metalness: 1, roughness: 0.13 }, { color: "#fff3dc", metalness: 1, roughness: 0.08 }],
};

/** A photo studio: gradient dome, one large softbox, strips and dark flags. */
function studio(renderer) {
  const room = new THREE.Scene();
  room.add(new THREE.Mesh(new THREE.SphereGeometry(50, 64, 48), new THREE.ShaderMaterial({
    side: THREE.BackSide,
    vertexShader: "varying vec3 p;void main(){p=normalize(position);gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}",
    fragmentShader: `varying vec3 p;void main(){
      float t=p.y*.85-p.x*.35;
      vec3 c=mix(vec3(.05,.055,.09),vec3(.42,.46,.58),smoothstep(-.55,-.05,t));
      c=mix(c,vec3(1.05,1.08,1.15),smoothstep(-.02,.6,t));
      gl_FragColor=vec4(c,1.);}`,
  })));
  const panel = (w, h, x, y, z, power) => {
    const m = new THREE.Mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({ color: new THREE.Color(power, power, power) }));
    m.position.set(x, y, z); m.lookAt(0, 0, 0); room.add(m);
  };
  panel(15, 11, -13, 15, 14, 9);
  panel(3, 24, 20, 0, 9, 5);
  panel(20, 2.5, 2, -17, 12, 1.8);
  panel(5, 5, 9, 9, 20, 3);
  return new THREE.PMREMGenerator(renderer).fromScene(room, 0.008).texture;
}

const canvas = document.createElement("canvas");
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, preserveDrawingBuffer: true });
renderer.toneMapping = THREE.NeutralToneMapping;
renderer.toneMappingExposure = 0.95;
const environment = studio(renderer);

const index = await (await fetch("/mesh/index.json")).json();
const loaded = {};
async function geometry({ file, vertices, faces }) {
  if (loaded[file]) return loaded[file];
  const data = await (await fetch(`/mesh/${file}`)).arrayBuffer();
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.BufferAttribute(new Float32Array(data, 0, vertices * 3), 3));
  g.setAttribute("normal", new THREE.BufferAttribute(new Float32Array(data, vertices * 12, vertices * 3), 3));
  g.setIndex(new THREE.BufferAttribute(new Uint32Array(data, vertices * 24, faces * 3), 1));
  return (loaded[file] = g);
}

/** Render one cursor to a PNG data URL. `pose` [x, y, z] switches to perspective. */
window.renderCursor = async (pack, role, size, pose) => {
  const scene = new THREE.Scene(), group = new THREE.Group();
  scene.environment = environment;
  for (const [part, info] of Object.entries(index[role].parts)) {
    const mesh = new THREE.Mesh(await geometry(info), material({ ...PACKS[pack][part === "main" ? 0 : 1] }));
    if (part === "accent" && role === "fleur") mesh.position.z = 14;
    group.add(mesh);
  }
  scene.add(group);
  let camera;
  if (pose) {
    group.rotation.set(...pose);
    group.scale.z = 1.35;
    camera = new THREE.PerspectiveCamera(22, 1, 1, 1000);
    camera.position.z = 300;
  } else {
    camera = new THREE.OrthographicCamera(-50.5, 50.5, 50.5, -50.5, 1, 1000);
    camera.position.z = 300;
  }
  renderer.setSize(size, size, false);
  renderer.render(scene, camera);
  return canvas.toDataURL("image/png");
};
window.cursorIndex = index;
window.packIds = Object.keys(PACKS);
