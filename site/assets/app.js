(() => {
  const STR = window.STR, ASSETS = `${window.ROOT}assets/cursors/`, VERSION = `?v=${window.SPRITE_VERSION}`;
  // One sheet per pack, 5 x 3 cells, in the order of the tiles on the page.
  const PACKS = [
    { id: "cherry", name: "Cherry", ground: "#ffb3c1" },
    { id: "chrome", name: "Chrome", ground: "#c5d1e6" },
    { id: "cobalt", name: "Cobalt", ground: "#a9c2ff" },
    { id: "pearl", name: "Pearl", ground: "#dccbff" },
    { id: "gold", name: "Gold", ground: "#ffda80" },
  ];
  const HOTSPOT = { default: [6, 6], help: [6, 6], progress: [6, 6], pencil: [6, 6], "up-arrow": [50, 6], pointer: [40, 5] };
  const CURSOR = 48, CELL = 224;
  const $ = (s) => document.querySelector(s), $$ = (s) => [...document.querySelectorAll(s)];
  const root = document.documentElement;
  const calm = matchMedia("(prefers-reduced-motion: reduce)");
  const tiles = $$(".tile"), roles = tiles.map((t) => t.dataset.role);
  const packOf = Object.fromEntries(roles.map((r) => [r, 0]));  // role -> pack index
  const pins = new Set();
  let current = 0, cursorsOn = true, bag = [1, 2, 3, 4];

  /* Images */
  const load = (src) => { const i = new Image(); i.src = src; return i.decode().then(() => i); };
  const sheets = PACKS.map((p) => load(`${ASSETS}${p.id}.webp${VERSION}`));
  const ready = [];  // decoded sheets, by pack index
  function setSprite(el, p, role) {
    const i = roles.indexOf(role);
    el.style.backgroundImage = `url("${ASSETS}${PACKS[p].id}.webp${VERSION}")`;
    el.style.backgroundPosition = `${(i % 5) * 25}% ${Math.floor(i / 5) * 50}%`;
  }

  // The hero cursors shrink away one after another and come back in the new pack.
  const heroes = $$("[data-hero]");
  let round = 0;
  async function swapHero(p) {
    const mine = ++round, src = (el) => `${ASSETS}${PACKS[p].id}-${el.dataset.hero}.webp${VERSION}`;
    await Promise.all(heroes.map((el) => load(src(el)).catch(() => {})));
    if (mine !== round) return;
    heroes.forEach((el, i) => {
      if (calm.matches) { el.src = src(el); return; }
      setTimeout(() => {
        if (mine !== round) return;
        el.classList.remove("in"); el.classList.add("out");
        setTimeout(() => {
          if (mine !== round) return;
          el.src = src(el);
          el.classList.add("in"); el.classList.remove("out");
        }, 230);
      }, i * 45);
    });
  }

  /* CSS cursors: 48px, with a sharp 2x version where image-set() works */
  const cache = {};
  function cssCursor(p, role) {
    const key = p + role, sheet = ready[p];
    if (cache[key] || !sheet) return cache[key] || "";
    const i = roles.indexOf(role), hot = (HOTSPOT[role] || [50, 50]).map((n) => Math.round(n * CURSOR / 100)).join(" ");
    const url = (size) => {
      const c = document.createElement("canvas"), ctx = c.getContext("2d");
      c.width = c.height = size;
      ctx.imageSmoothingQuality = "high";
      ctx.drawImage(sheet, (i % 5) * CELL, Math.floor(i / 5) * CELL, CELL, CELL, 0, 0, size, size);
      return `url("${c.toDataURL()}")`;
    };
    const set = `image-set(${url(CURSOR)} 1x, ${url(CURSOR * 2)} 2x) ${hot}, auto`;
    return (cache[key] = CSS.supports("cursor", set) ? set : `${url(CURSOR)} ${hot}, auto`);
  }

  /* State -> page */
  function render() {
    const pack = PACKS[current];
    root.style.setProperty("--ground", pack.ground);
    $('meta[name="theme-color"]').content = pack.ground;
    for (const role of ["default", "pointer", "text"]) {
      const cursor = cursorsOn && cssCursor(packOf[role], role);
      if (cursor) root.style.setProperty(`--cur-${role}`, cursor);
      else root.style.removeProperty(`--cur-${role}`);
    }
    tiles.forEach((tile) => {
      const role = tile.dataset.role, p = packOf[role];
      setSprite(tile.firstElementChild, p, role);
      tile.style.setProperty("--g", PACKS[p].ground);
      tile.style.cursor = cursorsOn ? cssCursor(p, role) : "";
      tile.setAttribute("aria-pressed", pins.has(role));
      tile.title = pins.has(role) ? STR.pinned : STR.pin_hint;
    });
    bagButtons.forEach((b, i) => {
      b.setAttribute("aria-pressed", i === current);
      b.classList.toggle("used", i !== current && !bag.includes(i));
    });
    $("#unpin").hidden = !pins.size;
    $("#toggle").textContent = cursorsOn ? STR.cursor_off : STR.cursor_on;
    if ($("#now").textContent !== pack.name) $("#now").textContent = pack.name;
  }

  /* Shuffling */
  const mode = () => $("input[name=mode]:checked").value;
  function use(p) {
    current = p;
    bag = bag.filter((i) => i !== p);
    for (const r of roles) if (!pins.has(r)) packOf[r] = p;
    swapHero(p);
    render();
  }
  function mix() {
    for (const r of roles) {
      if (pins.has(r)) continue;
      const others = PACKS.map((_, i) => i).filter((i) => i !== packOf[r]);
      packOf[r] = others[Math.floor(Math.random() * others.length)];
    }
  }
  function draw() {
    if (!bag.length) bag = PACKS.map((_, i) => i).filter((i) => i !== current);
    return bag[Math.floor(Math.random() * bag.length)];
  }
  function shuffle(kind) {
    if (kind === "role") { mix(); render(); } else use(draw());
  }

  const bagButtons = PACKS.map((pack, i) => {
    const b = document.createElement("button");
    b.type = "button";
    b.setAttribute("aria-label", pack.name);
    b.title = pack.name;
    const sprite = document.createElement("i");
    sprite.className = "sprite";
    setSprite(sprite, i, "default");
    b.append(sprite);
    b.onclick = () => use(i);
    $("#bag").append(b);
    return b;
  });
  $$("[data-shuffle]").forEach((b) => b.addEventListener("click", () => shuffle(b.closest("#try") ? mode() : "theme")));
  addEventListener("keydown", (e) => {
    if (e.ctrlKey && e.altKey && e.code === "KeyR") { e.preventDefault(); shuffle(mode()); }
  });
  $$("input[name=mode]").forEach((i) => i.addEventListener("change", () => {
    if (i.value === "theme") use(current); else shuffle("role");
  }));
  tiles.forEach((tile) => tile.addEventListener("click", () => {
    const role = tile.dataset.role;
    if (!pins.delete(role)) pins.add(role);
    render();
  }));
  $("#unpin").onclick = () => { pins.clear(); render(); $("#toggle").focus(); };
  $("#toggle").onclick = () => { cursorsOn = !cursorsOn; render(); };

  $("input[name=mode][value=role]").checked = true;
  mix();
  // Keep the page's own pointer matched to the hero until the first shuffle.
  for (const r of ["default", "pointer", "text"]) packOf[r] = 0;
  render();
  sheets.forEach((s, i) => s.then((img) => { ready[i] = img; render(); }).catch(() => {}));

  /* Downloads: link straight to the newest files, else to the release page */
  const ua = navigator.userAgent, phone = /Android|iPhone|iPad|Mobile/.test(ua);
  const mine = phone ? null : /Windows/.test(ua) ? ["Windows", "setup"] : /Linux/.test(ua) ? ["Linux", "appimage"] : null;
  if (mine) $("#cta").textContent = STR.cta_for.replace("{os}", mine[0]);
  // The other system gets its own button, so nobody has to scroll to the download list.
  const alt = $("#alt"), other = mine && (mine[0] === "Windows" ? ["Linux", "appimage"] : ["Windows", "setup"]);
  if (other) { alt.textContent = STR.cta_for.replace("{os}", other[0]); alt.hidden = false; }
  const match = { setup: /Setup.*\.exe$/, portable: /Portable.*\.zip$/, appimage: /\.AppImage$/ };
  fetch("https://api.github.com/repos/tx207/cursor-shuffle/releases/latest")
    .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
    .then((release) => {
      for (const [key, pattern] of Object.entries(match)) {
        const asset = release.assets.find((a) => pattern.test(a.name));
        if (!asset) continue;
        const link = $(`[data-file=${key}]`);
        link.href = asset.browser_download_url;
        link.querySelector("small").textContent = `${asset.name} · ${Math.round(asset.size / 1e6)} MB`;
        if (mine && mine[1] === key) $("#cta").href = asset.browser_download_url;
        if (other && other[1] === key) alt.href = asset.browser_download_url;
        // Name the file the release actually ships, so the command never needs a wildcard.
        if (key === "appimage") $("#cmd").textContent = `cd ~/Downloads\nchmod +x ${asset.name}\n./${asset.name}`;
      }
      $("#version b").textContent = release.tag_name.replace(/^v/, "");
      $("#version").hidden = false;
    })
    .catch(() => {  // offline or rate limited: the buttons open the release page
      $$("[data-file]").forEach((a) => (a.querySelector("small").textContent = a.dataset.fallback));
    });

  $("#copy").onclick = async (e) => {
    try { await navigator.clipboard.writeText($("#cmd").textContent); } catch { return; }
    e.target.textContent = STR.copied;
    setTimeout(() => (e.target.textContent = STR.copy), 1600);
  };
})();
