// The native view sends only a state, app visibility, and the reduced-motion preference.
(() => {
  const T = NaviThree;
  const canvas = document.querySelector("canvas");
  const actions = new Map();
  let state = "idle", requestedState = "idle", active = true, reduced = false;
  let modelReady = false, mixer, renderer, camera, scene, previousTime;
  let transition, reducedSuccessTimer;

  function blendTo(target) {
    clearTimeout(reducedSuccessTimer);
    const action = actions.get(target);
    if (!action.isScheduled() || action.paused) {
      action.reset().setEffectiveWeight(0).play();
    }
    const from = new Map();
    for (const [name, current] of actions) from.set(name, current.getEffectiveWeight());
    transition = { target, from, elapsed: 0 };
  }

  function blend(dt) {
    if (!transition) return;
    transition.elapsed += dt;
    const t = Math.min(1, transition.elapsed / 0.34);
    const ease = t * t * (3 - 2 * t);
    for (const [name, action] of actions) {
      const start = transition.from.get(name);
      const end = Number(name === transition.target);
      action.setEffectiveWeight(start + (end - start) * ease);
      if (t === 1 && end === 0 && action.isScheduled()) action.stop().setEffectiveWeight(0);
    }
    if (t === 1) transition = null;
  }

  function tick(time) {
    const dt = previousTime === undefined ? 0 : (time - previousTime) / 1000;
    if (previousTime !== undefined && dt < 1 / 32) return;
    previousTime = time;
    blend(Math.min(dt, 0.1));
    mixer.update(Math.min(dt, 0.1));
    renderer.render(scene, camera);
  }

  function updatePlayback() {
    if (!modelReady) return;
    previousTime = undefined;
    clearTimeout(reducedSuccessTimer);
    renderer.setAnimationLoop(null);
    if (!active || document.hidden) return;
    if (!reduced) {
      renderer.setAnimationLoop(tick);
      return;
    }
    blend(1);
    const action = actions.get(state);
    action.time = action.getClip().duration * 0.4;
    mixer.update(0);
    renderer.render(scene, camera);
    if (state === "success") {
      reducedSuccessTimer = setTimeout(() => { setState("idle"); updatePlayback(); }, action.getClip().duration * 1000);
    }
  }

  function setState(next) {
    if (state === next || (modelReady && !actions.has(next))) return;
    state = next;
    if (modelReady) blendTo(state);
  }

  function configure(next, visible, reduceMotion) {
    if (requestedState !== next) {
      requestedState = next;
      setState(next);
    }
    active = visible;
    reduced = reduceMotion;
    updatePlayback();
  }

  async function load(encodedModel) {
    renderer = new T.WebGLRenderer({ canvas, alpha: true, antialias: true, powerPreference: "low-power" });
    renderer.setClearColor(0, 0);
    renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 2));
    renderer.outputColorSpace = T.SRGBColorSpace;
    renderer.toneMapping = T.ACESFilmicToneMapping;
    scene = new T.Scene();
    camera = new T.OrthographicCamera(-2.55, 2.55, 2.55, -2.55, 0.1, 50);
    camera.position.set(0, 0.45, 10);
    camera.lookAt(0, 0.24, 0);
    const pmrem = new T.PMREMGenerator(renderer);
    const room = new T.RoomEnvironment();
    scene.environment = pmrem.fromScene(room, 0.04).texture;
    scene.environmentIntensity = 0.48;
    room.dispose();
    pmrem.dispose();
    scene.add(new T.HemisphereLight(0xfff3cd, 0xffe2ed, 1.1));
    const key = new T.DirectionalLight(0xfff4e7, 1.85);
    key.position.set(-3, 5, 5);
    const fill = new T.DirectionalLight(0xeaf3ff, 0.8);
    fill.position.set(3, 2, 4);
    scene.add(key, fill);
    const raw = atob(encodedModel);
    const bytes = new Uint8Array(raw.length);
    for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
    const gltf = await new T.GLTFLoader().parseAsync(bytes.buffer, "");
    scene.add(gltf.scene);
    mixer = new T.AnimationMixer(gltf.scene);
    for (const clip of gltf.animations) {
      const oneShot = clip.name === "success";
      const action = mixer.clipAction(clip);
      action.setLoop(oneShot ? T.LoopOnce : T.LoopRepeat, oneShot ? 1 : Infinity);
      action.clampWhenFinished = oneShot;
      action.setEffectiveWeight(0);
      actions.set(clip.name, action);
    }
    if (!actions.has(state)) state = "idle";
    actions.get(state).setEffectiveWeight(1).play();
    mixer.addEventListener("finished", ({ action }) => {
      if (state === "success" && action === actions.get(state)) setState("idle");
    });
    modelReady = true;
    function resize() {
      const width = Math.max(1, canvas.clientWidth);
      const height = Math.max(1, canvas.clientHeight);
      renderer.setSize(width, height, false);
      camera.right = 2.55 * width / height;
      camera.left = -camera.right;
      camera.updateProjectionMatrix();
      updatePlayback();
    }
    new ResizeObserver(resize).observe(canvas);
    document.addEventListener("visibilitychange", updatePlayback);
    resize();
    return true;
  }

  window.naviAvatar = { load, configure };
})();
