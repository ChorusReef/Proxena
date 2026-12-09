// src/atlas.ts
var CELL_WIDTH = 192;
var CELL_HEIGHT = 208;
var row = (rowIndex, durations) => durations.map((duration, column) => ({ row: rowIndex, column, duration }));
var DEFAULT_SEQUENCES = {
  idle: row(0, [280, 110, 110, 140, 140, 320]),
  "running-right": row(1, [120, 120, 120, 120, 120, 120, 120, 220]),
  "running-left": row(2, [120, 120, 120, 120, 120, 120, 120, 220]),
  waving: row(3, [140, 140, 140, 280]),
  jumping: row(4, [140, 140, 140, 140, 280]),
  failed: row(5, [140, 140, 140, 140, 140, 140, 140, 240]),
  waiting: row(6, [150, 150, 150, 150, 150, 260]),
  running: row(7, [120, 120, 120, 120, 120, 220]),
  review: row(8, [150, 150, 150, 150, 150, 280]),
  "look-around": [...row(9, [190, 150, 150, 150, 190, 150, 150, 150]), ...row(10, [190, 150, 150, 150, 190, 150, 150, 240])],
  resting: [
    { row: 6, column: 2, duration: 650 },
    { row: 6, column: 3, duration: 220 },
    { row: 6, column: 4, duration: 650 },
    { row: 6, column: 3, duration: 220 }
  ],
  sleeping: [
    { row: 5, column: 2, duration: 320 },
    { row: 5, column: 3, duration: 420 },
    { row: 5, column: 4, duration: 1400 },
    { row: 5, column: 5, duration: 520 },
    { row: 5, column: 4, duration: 1400 }
  ]
};

// src/animator.ts
var SpriteAnimator = class {
  #element;
  #style;
  #scale = 0.5;
  #sequences;
  #state;
  #baseState;
  #frameIndex = 0;
  #timer;
  #paused = false;
  #reducedMotion;
  #loop = true;
  #cycles = Infinity;
  #completedCycles = 0;
  #returnTo;
  #onStateChange;
  #onFrame;
  constructor(element, options) {
    this.#element = element;
    this.#style = options.styleTarget ?? element.style;
    this.#sequences = { ...DEFAULT_SEQUENCES, ...options.sequences };
    this.#state = options.state ?? "idle";
    this.#baseState = this.#state;
    this.#reducedMotion = options.reducedMotion ?? false;
    this.#onStateChange = options.onStateChange;
    this.#onFrame = options.onFrame;
    this.#style.backgroundImage = `url("${options.atlasUrl.replaceAll('"', "%22")}")`;
    this.setScale(options.scale ?? 0.5);
    this.#paint();
    if (!this.#reducedMotion) this.#schedule();
  }
  get state() {
    return this.#state;
  }
  setScale(scale) {
    const safeScale = Number.isFinite(scale) ? Math.min(4, Math.max(0.1, scale)) : 0.5;
    this.#scale = safeScale;
    this.#style.width = `${CELL_WIDTH * safeScale}px`;
    this.#style.height = `${CELL_HEIGHT * safeScale}px`;
    this.#style.backgroundSize = `${CELL_WIDTH * 8 * safeScale}px auto`;
    this.#element.dataset.scale = String(safeScale);
  }
  setReducedMotion(reduced) {
    this.#reducedMotion = reduced;
    if (reduced) this.pause();
    else this.resume();
  }
  setState(state) {
    this.#baseState = state;
    this.#start(state, { loop: true });
  }
  play(state, options = {}) {
    this.#start(state, options);
  }
  pause() {
    this.#paused = true;
    this.#clearTimer();
  }
  resume() {
    if (!this.#paused && this.#timer !== void 0) return;
    this.#paused = false;
    if (!this.#reducedMotion) this.#schedule();
  }
  destroy() {
    this.#clearTimer();
    this.#paused = true;
  }
  #start(state, options) {
    this.#clearTimer();
    this.#state = state;
    this.#frameIndex = 0;
    this.#loop = options.loop ?? true;
    this.#cycles = options.cycles ?? (this.#loop ? Infinity : 1);
    this.#completedCycles = 0;
    this.#returnTo = options.returnTo;
    this.#paint();
    this.#onStateChange?.(state);
    if (!this.#reducedMotion && !this.#paused) this.#schedule();
  }
  #paint() {
    const frames = this.#sequences[this.#state] ?? this.#sequences.idle;
    const frame = frames[this.#frameIndex] ?? frames[0];
    this.#style.backgroundPosition = `${-frame.column * CELL_WIDTH * this.#scale}px ${-frame.row * CELL_HEIGHT * this.#scale}px`;
    this.#onFrame?.(frame);
  }
  #schedule() {
    if (this.#paused || this.#reducedMotion) return;
    const frames = this.#sequences[this.#state] ?? this.#sequences.idle;
    const frame = frames[this.#frameIndex] ?? frames[0];
    this.#timer = setTimeout(() => {
      const next = this.#frameIndex + 1;
      if (next >= frames.length) {
        this.#completedCycles += 1;
        if (!this.#loop || this.#completedCycles >= this.#cycles) {
          if (this.#returnTo) this.#start(this.#returnTo, { loop: true });
          return;
        }
        this.#frameIndex = 0;
      } else this.#frameIndex = next;
      this.#paint();
      this.#schedule();
    }, frame.duration);
  }
  #clearTimer() {
    if (this.#timer) clearTimeout(this.#timer);
    this.#timer = void 0;
  }
};
export {
  SpriteAnimator
};
//# sourceMappingURL=animator.js.map
