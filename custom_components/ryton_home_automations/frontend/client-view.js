// The client's view of Ryton Home Automations, and the administrator's page:
// the link to the setup form and the Ryton Home app's account. Plain JavaScript, with no build step and nothing fetched
// from the internet.
//
// The view reads the upcoming schedule from the integration and makes
// short-term changes through the integration's own actions. It never changes
// the schedule itself.

const DOMAIN = 'ryton_home_automations'

const esc = (value) =>
  String(value ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c])

/** A room's icon: its own from Home Assistant, or one by its name. */
const ROOM_ICONS = [
  [/bath|shower|powder|toilet/i, 'mdi:shower'],
  [/bed|nursery|guest/i, 'mdi:bed-outline'],
  [/kitchen/i, 'mdi:stove'],
  [/dining|dinette/i, 'mdi:table-chair'],
  [/laundry/i, 'mdi:washing-machine'],
  [/office|study|library/i, 'mdi:desk'],
  [/garage/i, 'mdi:garage'],
  [/storage|closet|pantry/i, 'mdi:archive-outline'],
  [/play/i, 'mdi:toy-brick-outline'],
  [/living|family|den|lounge/i, 'mdi:sofa-outline'],
  [/succa|sukk/i, 'mdi:home-roof'],
  [/hall|entr|foyer|lobby|mud/i, 'mdi:door-open'],
  [/stair/i, 'mdi:stairs'],
  [/patio|porch|yard|garden|deck|outdoor|outside|pool/i, 'mdi:tree-outline'],
  [/basement|attic/i, 'mdi:home-floor-b'],
]
const roomIcon = (room) => room.icon || (ROOM_ICONS.find(([pattern]) => pattern.test(room.name)) || [null, 'mdi:door'])[1]

const addDays = (iso, n) => {
  const d = new Date(`${iso}T12:00:00`)
  d.setDate(d.getDate() + n)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

const weekdayOf = (iso) => new Date(`${iso}T12:00:00`).getDay() // 0 is Sunday

const STYLE = `
  :host { display: block; height: 100%; background: var(--primary-background-color, #f3f4f6); color: var(--primary-text-color, #1b2130); font-family: var(--paper-font-body1_-_font-family, system-ui, sans-serif); }
  * { box-sizing: border-box; }
  .bar { display: flex; align-items: center; gap: 8px; height: 56px; padding: 0 12px; background: var(--app-header-background-color, var(--primary-color, #2d5be3)); color: var(--app-header-text-color, #fff); font-size: 1.25rem; font-weight: 500; }
  .tabs { display: flex; gap: 4px; padding: 8px 12px 0; overflow-x: auto; border-bottom: 1px solid var(--divider-color, #d3d8df); background: var(--card-background-color, #fff); }
  .tab { border: 0; background: none; color: var(--secondary-text-color, #4a5563); font: inherit; font-weight: 600; padding: 10px 14px; border-bottom: 3px solid transparent; cursor: pointer; white-space: nowrap; }
  .tab[aria-selected="true"] { color: var(--primary-color, #2d5be3); border-bottom-color: var(--primary-color, #2d5be3); }
  main { max-width: 1040px; margin: 0 auto; padding: 16px 12px 48px; display: grid; gap: 16px; }
  /* The page scrolls inside the panel, sized to the window, so the navigation can stay in view. */
  .scroll { height: calc(100vh - 56px); height: calc(100dvh - 56px); overflow-y: auto; }
  .card { background: var(--card-background-color, #fff); border: 1px solid var(--divider-color, #d3d8df); border-radius: 12px; padding: 16px; display: grid; gap: 12px; }
  h2 { margin: 0; font-size: 1.1rem; }
  h3 { margin: 0; font-size: 1rem; }
  p { margin: 0; }
  .muted { color: var(--secondary-text-color, #4a5563); font-size: 0.92rem; }
  .day-title { display: flex; flex-wrap: wrap; align-items: baseline; gap: 8px; }
  .tag { font-size: 0.8rem; font-weight: 600; padding: 2px 8px; border-radius: 999px; background: var(--secondary-background-color, #e7eaee); color: var(--secondary-text-color, #4a5563); }
  .auto { display: grid; grid-template-columns: minmax(64px, auto) 1fr; gap: 4px 12px; padding: 10px 0; border-top: 1px solid var(--divider-color, #d3d8df); }
  .auto.past { opacity: 0.5; }
  .time { font-weight: 700; font-variant-numeric: tabular-nums; }
  .auto-name { font-weight: 600; }
  .lines { grid-column: 2; display: grid; gap: 2px; font-size: 0.92rem; }
  .room-link { border: 0; background: none; padding: 0; font: inherit; font-weight: 600; color: var(--primary-color, #2d5be3); cursor: pointer; }
  .row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
  .between { justify-content: space-between; }
  label.field { display: grid; gap: 4px; font-size: 0.9rem; font-weight: 600; }
  input, select { font: inherit; padding: 8px 10px; border: 1px solid var(--divider-color, #c4cad3); border-radius: 8px; background: var(--card-background-color, #fff); color: inherit; min-height: 40px; }
  input[type="number"] { width: 96px; }
  input[type="checkbox"] { min-height: 0; width: 18px; height: 18px; }
  .btn { font: inherit; font-weight: 600; padding: 9px 16px; border-radius: 8px; border: 1px solid var(--primary-color, #2d5be3); background: var(--primary-color, #2d5be3); color: var(--text-primary-color, #fff); cursor: pointer; min-height: 40px; }
  .btn.ghost { background: transparent; color: var(--primary-color, #2d5be3); }
  .btn.danger { background: transparent; border-color: var(--error-color, #b3261e); color: var(--error-color, #b3261e); }
  .btn:disabled { opacity: 0.5; cursor: default; }
  .item { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; padding: 10px 0; border-top: 1px solid var(--divider-color, #d3d8df); }
  .item:first-of-type { border-top: 0; }
  .error { color: var(--error-color, #b3261e); font-weight: 600; }
  .notice { color: var(--success-color, #0f7a48); font-weight: 600; }
  .checks { display: flex; flex-wrap: wrap; gap: 6px 16px; }
  .checks label { display: flex; align-items: center; gap: 6px; font-weight: 400; font-size: 0.95rem; }
  .entity { display: grid; grid-template-columns: 1fr auto; gap: 6px 12px; align-items: center; padding: 6px 0; border-top: 1px solid var(--divider-color, #d3d8df); }
  .state { font-weight: 700; }
  .state.off { color: var(--error-color, #b3261e); }
  .state.on { color: var(--success-color, #0f7a48); }
  a.btn { text-decoration: none; display: inline-flex; align-items: center; }
  .tiles { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 10px; }
  .tile { display: grid; gap: 4px; align-content: space-between; aspect-ratio: 1; text-align: left; font: inherit; color: inherit; padding: 12px; border: 1px solid var(--divider-color, #d3d8df); border-radius: 12px; background: var(--secondary-background-color, #f3f4f6); cursor: pointer; }
  .tile-icon { display: grid; place-items: center; width: 44px; height: 44px; border-radius: 50%; background: rgba(45, 91, 227, 0.12); color: var(--primary-color, #2d5be3); }
  .tile:hover, .line:hover { border-color: var(--primary-color, #2d5be3); }
  /* A room whose scheduling is off: slightly red, with no words (Nosson, 13 December 2026). */
  .tile.off { background: rgba(219, 68, 55, 0.12); }
  .tile strong { font-size: 1rem; }
  .line { display: flex; justify-content: space-between; align-items: center; gap: 12px; width: 100%; text-align: left; font: inherit; color: inherit; padding: 12px; border: 1px solid var(--divider-color, #d3d8df); border-radius: 10px; background: var(--card-background-color, #fff); cursor: pointer; }
  .list { display: grid; gap: 8px; }
  .back { border: 0; background: none; padding: 4px 0; font: inherit; font-weight: 600; color: var(--primary-color, #2d5be3); cursor: pointer; justify-self: start; }
  .suspended { text-decoration: line-through; opacity: 0.7; }
  fieldset { border: 0; margin: 0; padding: 0; display: grid; gap: 10px; }
  fieldset:disabled { opacity: 0.45; }
  .check { display: flex; align-items: center; gap: 8px; font-weight: 600; }
  .indent { margin-left: 26px; display: grid; gap: 6px; justify-items: start; }
  .row.bottom { align-items: flex-end; }
  .overlay { position: fixed; inset: 0; z-index: 10; display: grid; place-items: center; padding: 16px; background: rgb(0 0 0 / 0.45); }
  .popup { width: min(520px, 100%); max-height: calc(100vh - 32px); overflow-y: auto; background: var(--card-background-color, #fff); border-radius: 14px; padding: 18px; display: grid; gap: 14px; box-shadow: 0 10px 40px rgb(0 0 0 / 0.3); }
  .climate-device { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; padding: 8px 0; border-top: 1px solid var(--divider-color); }
  .climate-device > div { flex: 1 1 220px; }
  .climate-set { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 10px 16px; padding: 4px 0 10px; }
  .climate-set .field { margin: 0; }
  .climate-room { padding: 10px 0; border-top: 1px solid var(--divider-color); }
  .climate-room:first-child { border-top: 0; padding-top: 0; }
  .climate-room h3 { margin: 0 0 6px; }
  .climate-step { display: flex; align-items: center; gap: 8px; }
  .climate-step strong { min-width: 3.5em; text-align: center; font-size: 1.1rem; }
  .climate-fine { display: grid; gap: 4px; }
  .climate-wake { display: grid; gap: 8px; margin-top: 16px; padding-top: 14px; border-top: 1px solid var(--divider-color, #e3e7ee); justify-items: start; }
  .climate-wake .row { width: 100%; }
  .climate-wake p { margin: 0; }
  .climate-fine-title { font-size: 0.9rem; }
  .climate-sign { min-width: 44px; padding-left: 0; padding-right: 0; font-size: 1.3rem; font-weight: 700; line-height: 1; }
  .facts { display: grid; grid-template-columns: auto 1fr; gap: 4px 14px; font-size: 0.95rem; }
  .facts strong { font-variant-numeric: tabular-nums; }
  .month { display: grid; gap: 8px; }
  .month-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; font-weight: 700; }
  .month-grid { display: grid; grid-template-columns: repeat(7, 1fr); gap: 4px; text-align: center; }
  .month-grid .dow { font-size: 0.78rem; font-weight: 700; color: var(--secondary-text-color, #4a5563); padding: 4px 0; }
  .month-grid button { font: inherit; padding: 8px 0; border: 1px solid transparent; border-radius: 8px; background: var(--secondary-background-color, #f3f4f6); color: inherit; cursor: pointer; }
  .month-grid button:hover:not(:disabled) { border-color: var(--primary-color, #2d5be3); }
  .month-grid button:disabled { opacity: 0.35; cursor: default; }
  .month-grid button.today { font-weight: 800; box-shadow: inset 0 0 0 2px var(--primary-color, #2d5be3); }
  .month-grid button.chosen { background: var(--primary-color, #2d5be3); color: var(--text-primary-color, #fff); }
  .month-grid button.within { background: color-mix(in srgb, var(--primary-color, #2d5be3) 18%, transparent); }
  .drop { display: flex; justify-content: space-between; align-items: center; gap: 8px; width: 100%; font: inherit; font-weight: 600; color: inherit; text-align: left; padding: 10px 12px; border: 1px solid var(--divider-color, #d3d8df); border-radius: 10px; background: var(--secondary-background-color, #f3f4f6); cursor: pointer; }
  .drop[aria-expanded="true"] { border-color: var(--primary-color, #2d5be3); }
  .drop-arrow { display: inline-grid; place-items: center; width: 30px; height: 30px; margin-left: 6px; border-radius: 50%; border: 1.5px solid var(--primary-color, #2d5be3); color: var(--primary-color, #2d5be3); font-size: 1.1rem; line-height: 1; vertical-align: middle; }
  .drop[aria-expanded="true"] .drop-arrow { background: var(--primary-color, #2d5be3); color: var(--text-primary-color, #fff); }
  .drop-list { display: grid; gap: 8px; padding: 4px 12px 8px; }
  .conflicts { margin: 0 0 12px; padding-left: 20px; display: grid; gap: 8px; }
  .drop-list label { display: flex; align-items: center; gap: 8px; font-size: 0.95rem; }
  .section-head { margin: 8px 4px -4px; display: grid; gap: 4px; }
  .section-head h2 { font-size: 1.2rem; }
  .auto.editable { grid-template-columns: 64px 1fr auto; }
  .auto.editable .lines { grid-column: 2; }
  .auto .edit { grid-column: 3; grid-row: 1 / span 2; align-self: center; }
  .left-out { color: var(--secondary-text-color, #4a5563); font-style: italic; }
  .ent { display: grid; grid-template-columns: 1fr auto; gap: 6px 12px; align-items: center; padding: 8px 0; border-top: 1px solid var(--divider-color, #d3d8df); }
  .ent .muted { grid-column: 1 / -1; }
  .ent select { max-width: 220px; }
  .day-parts { display: grid; }
  .day-part { padding: 12px 0; border-top: 1px solid var(--divider-color, #d3d8df); display: grid; gap: 8px; }
  .day-part .day-title h2 { font-size: 1rem; }
  .day-toggle { display: flex; justify-content: space-between; align-items: center; gap: 8px; width: 100%; padding: 8px 10px; border: 0; border-radius: 8px; background: rgba(127, 127, 127, 0.07); color: inherit; font: inherit; text-align: left; cursor: pointer; }
  .days-ahead { display: flex; align-items: center; gap: 8px; }
  .or { margin: 4px 0; text-align: left; font-weight: 800; }
  .until-part { display: grid; gap: 10px; }
  .page-title { margin: 0 4px; font-size: 1.5rem; }
  .room-page { display: grid; gap: 16px; }
  .room-sections { display: grid; gap: 16px; min-width: 0; }
  .room-nav { position: sticky; top: 0; z-index: 2; display: flex; flex-wrap: wrap; gap: 6px; padding: 8px 0; background: var(--primary-background-color, #f3f4f6); }
  .room-nav button { font: inherit; font-size: 0.9rem; font-weight: 600; padding: 6px 12px; border: 1px solid var(--divider-color, #d3d8df); border-radius: 999px; background: var(--card-background-color, #fff); color: var(--primary-color, #2d5be3); cursor: pointer; }
  .room-sections > [id] { scroll-margin-top: 56px; }
  @media (min-width: 760px) {
    .room-page { grid-template-columns: 190px 1fr; align-items: start; }
    .room-nav { flex-direction: column; flex-wrap: nowrap; top: 12px; padding: 0; background: none; }
    .room-nav button { text-align: left; border-radius: 8px; }
    .room-sections > [id] { scroll-margin-top: 12px; }
  }
  .section-note { margin: 0 4px; }
  .up-auto { border-top: 1px solid var(--divider-color, #d3d8df); scroll-margin-top: 8px; }
  .up-auto:first-child { border-top: 0; }
  .up-auto.past { opacity: 0.55; }
  .up-head { display: grid; grid-template-columns: 96px 1fr auto; gap: 12px; align-items: center; width: 100%; padding: 14px 0; font-size: 1.12rem; border: 0; background: none; color: inherit; font: inherit; text-align: left; cursor: pointer; }
  .up-head .auto-name { font-weight: 700; }
  .up-head .up-count { display: inline-flex; align-items: center; gap: 8px; font-size: 0.92rem; }
  .up-arrow { display: inline-grid; place-items: center; width: 30px; height: 30px; border-radius: 50%; border: 1.5px solid var(--primary-color, #2d5be3); color: var(--primary-color, #2d5be3); font-size: 1.05rem; line-height: 1; }
  .up-head[aria-expanded="true"] .up-arrow { background: var(--primary-color, #2d5be3); color: var(--text-primary-color, #fff); }
  .up-hint { margin: 0; padding: 0 0 8px 108px; }
  .up-rooms { display: grid; gap: 6px; padding: 0 0 12px 108px; }
  .up-room { display: flex; justify-content: space-between; align-items: center; gap: 8px; width: 100%; padding: 8px 12px; border: 1px solid var(--divider-color, #d3d8df); border-radius: 8px; background: var(--card-background-color, #fff); color: inherit; font: inherit; font-weight: 600; text-align: left; cursor: pointer; }
  .up-all { font-weight: 400; padding-top: 4px; }
  .up-room.off { cursor: default; color: var(--secondary-text-color, #4a5563); opacity: 0.55; font-weight: 400; background: var(--secondary-background-color, #f3f4f6); }
  .up-what { display: grid; gap: 4px; padding: 6px 12px 2px; font-size: 0.92rem; }
  .up-what div { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px; }
  .up-set { border: 1px solid var(--divider-color, #d3d8df); border-radius: 6px; padding: 1px 8px; background: var(--secondary-background-color, #f3f4f6); }
  .up-line { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 12px; }
  .up-line .up-head { width: auto; grid-template-columns: 96px auto; }
  .up-line .up-tail { flex: 1; display: flex; justify-content: flex-end; }
  .up-line .up-change { padding: 0; }
  @media (max-width: 520px) { .up-rooms, .up-hint { padding-left: 0; } }
  #up-results { max-height: 380px; overflow-y: auto; }
  .homeaway { display: inline-flex; align-items: center; gap: 8px; font-weight: 600; cursor: pointer; }
  .homeaway span { color: var(--secondary-text-color, #4a5563); }
  .homeaway span.on { color: var(--primary-text-color, #1b2130); }
  .homeaway input { appearance: none; -webkit-appearance: none; position: relative; width: 44px; height: 24px; margin: 0; border-radius: 999px; background: var(--success-color, #0f7a48); cursor: pointer; min-height: 0; padding: 0; border: 0; }
  .homeaway input::after { content: ''; position: absolute; top: 3px; left: 3px; width: 18px; height: 18px; border-radius: 50%; background: #fff; transition: transform 0.15s; }
  .homeaway input:checked { background: var(--error-color, #b3261e); }
  .homeaway input:checked::after { transform: translateX(20px); }
  .up-change { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding: 0 0 10px 108px; }
  .confirm-box { padding: 10px 12px; border-radius: 10px; background: var(--secondary-background-color, #f3f4f6); display: grid; gap: 4px; }
  @media (max-width: 520px) { .up-change { padding-left: 0; } }
  .ygrid { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 4px; }
  .ydow { font-size: 0.78rem; font-weight: 700; text-align: center; color: var(--secondary-text-color, #4a5563); padding: 4px 0; }
  .ycell { position: relative; display: flex; flex-direction: column; align-items: stretch; gap: 2px; min-height: 92px; padding: 4px 5px; border: 1px solid var(--divider-color, #d3d8df); border-radius: 8px; background: var(--card-background-color, #fff); color: inherit; font: inherit; text-align: left; cursor: pointer; overflow: hidden; }
  .ycell.empty { border: 0; background: none; cursor: default; }
  .ycell.out { opacity: 0.35; cursor: default; }
  .ycell.today { background: color-mix(in srgb, var(--primary-color, #2d5be3) 14%, var(--card-background-color, #fff)); border-color: var(--primary-color, #2d5be3); }
  .ycell.today .ynum { align-self: flex-start; padding: 0 7px; border-radius: 999px; background: var(--primary-color, #2d5be3); color: var(--text-primary-color, #fff); }
  .ycell.chosen { border: 2px solid var(--primary-color, #2d5be3); }
  .ynum { font-weight: 800; font-size: 0.9rem; }
  .ytag { font-size: 0.68rem; font-weight: 700; color: var(--primary-color, #2d5be3); line-height: 1.2; }
  .ylines { display: grid; gap: 1px; }
  .yline { font-size: 0.7rem; line-height: 1.25; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .yline.more { color: var(--secondary-text-color, #4a5563); }
  .ycount { display: none; }
  @media (max-width: 640px) {
    .ycell { min-height: 54px; }
    .ylines, .ytag { display: none; }
    .ycount { display: block; position: absolute; right: 5px; bottom: 4px; font-size: 0.72rem; font-weight: 700; color: var(--secondary-text-color, #4a5563); }
  }
  .card-group { display: grid; gap: 6px; }
  .card-head { margin: 0 4px; }
  h2.card-head, .card-head h2 { font-size: 1.15rem; }
  .floor-name { font-size: 0.8rem; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em; color: var(--secondary-text-color, #4a5563); }
`

class RytonClientView extends HTMLElement {
  constructor() {
    super()
    this.attachShadow({ mode: 'open' })
    this._data = null
    this._tab = 'quick' // the view opens on Quick settings
    this._room = ''
    this._upOpen = {} // on the Upcoming tab, the automations and rooms opened, by key
    this._upAll = false // on the Upcoming tab, whether the rooms an automation does not change are shown
    this._year = null // the coming year, each date with its automations by time and name
    this._yearAt = 0 // when the year was last read
    this._upMonth = '' // the month the Upcoming calendar shows, as YYYY-MM
    this._upDate = '' // the date chosen on it
    this._dayDetail = {} // dates read in full, for what each automation does in each room
    this._search = '' // the Upcoming search, as typed
    this._message = null
    this._busy = false
    this._form = this._emptyForm()
    this._quick = { early: '', simchaFrom: '', simchaUntil: '', simchaAt: '' }
    this._party = {} // the day party time being entered, by date
    this._night = {} // a night party's new time being entered, by the change's id
    this._until = {}
    this._untilFrom = {} // a room's scheduling: the first date, where it is not today
    this._away = { run: 'off', rooms: [], end: 'motzei', date: '' }
    this._popup = null // a pop-up that is open: { kind: 'early', at }, { kind: 'climate', entity, hours } or { kind: 'away' }
    this._at = { room: '', entity: '' } // where the Rooms tab is: the house, a room, or an entity
    this._child = {} // what is being filled in for a room's own Night (earlier, later or a clock time), by room
    this._dayOpen = {} // on a room's page, the days opened or closed by hand, by date
    this._cal = {} // each calendar on the page: what it fills in, the month it shows, and whether a range is half chosen
    this._timer = null
    // A tap closes a pop-up only when it both starts and ends outside it.
    this._pressedOutside = false
    this.shadowRoot.addEventListener('pointerdown', (event) => {
      this._pressedOutside = Boolean(event.target.dataset && event.target.dataset.overlay)
    })
    this.shadowRoot.addEventListener('click', (event) => this._click(event))
    this.shadowRoot.addEventListener('change', (event) => this._change(event))
    this.shadowRoot.addEventListener('input', (event) => {
      if (event.target.dataset && event.target.dataset.search !== undefined) {
        this._search = event.target.value
        const box = this.shadowRoot.getElementById('up-results')
        if (box) box.innerHTML = this._searchResults()
      }
    })
    // Enter in a time, date or number field is the same as leaving the field.
    this.shadowRoot.addEventListener('keydown', (event) => {
      const field = event.target
      if (event.key === 'Enter' && field.tagName === 'INPUT' && ['time', 'date', 'number'].includes(field.type)) {
        event.preventDefault()
        field.blur()
      }
    })
  }

  _emptyForm() {
    return {
      from: '',
      until: '',
      days: null, // the days found in the dates, each with whether it is ticked
      automation: '',
      mode: 'clock',
      clock: '',
      minutes: 30,
      direction: 'later',
    }
  }

  set hass(hass) {
    const first = !this._hass
    this._hass = hass
    if (first) this._load()
    const button = this.shadowRoot.querySelector('ha-menu-button')
    if (button) button.hass = hass
  }

  set narrow(narrow) {
    this._narrow = narrow
    const button = this.shadowRoot.querySelector('ha-menu-button')
    if (button) button.narrow = narrow
  }

  set panel(panel) {
    this._panel = panel
  }

  connectedCallback() {
    this._render()
    this._timer = setInterval(() => {
      if (!this._editing()) this._load()
    }, 60000)
  }

  disconnectedCallback() {
    clearInterval(this._timer)
    for (const timer of this._later || []) clearTimeout(timer)
  }

  /**
   * Read the house again a few times in the coming minute and a half. After a
   * climate choice the house answers at once and sets the devices one at a
   * time after it, so each device's line catches up.
   */
  _loadLater() {
    for (const timer of this._later || []) clearTimeout(timer)
    this._later = [5000, 20000, 45000, 90000].map((wait) =>
      setTimeout(() => {
        if (!this._busy && !this._editing()) this._load()
      }, wait),
    )
  }

  /** Whether the client is in the middle of filling something in. */
  _editing() {
    const active = this.shadowRoot.activeElement
    return Boolean(active && ['INPUT', 'SELECT'].includes(active.tagName))
  }

  async _load() {
    if (!this._hass) return
    try {
      this._data = await this._hass.callWS({ type: `${DOMAIN}/view`, days: 14 })
    } catch (error) {
      this._message = { error: `The schedule could not be read: ${error.message || error}` }
    }
    this._render()
  }

  async _service(service, data, wantAnswer = false) {
    const answer = await this._hass.callWS({
      type: 'call_service',
      domain: DOMAIN,
      service,
      service_data: data,
      return_response: wantAnswer,
    })
    return answer && answer.response
  }

  async _do(work, done) {
    this._busy = true
    this._message = null
    this._render()
    try {
      await work()
      this._message = done ? { notice: done } : null
    } catch (error) {
      this._message = { error: error.message || String(error) }
    }
    this._busy = false
    await this._load()
  }

  // --- words ---------------------------------------------------------------

  _date(iso, long = false) {
    const language = (this._hass && this._hass.locale && this._hass.locale.language) || 'en'
    return new Date(`${iso}T12:00:00`).toLocaleDateString(
      language,
      long ? { weekday: 'long', day: 'numeric', month: 'long' } : { day: 'numeric', month: 'short' },
    )
  }

  /** A date as DD/MM/YYYY. */
  _numeric(iso) {
    const [year, month, day] = iso.split('-')
    return `${day}/${month}/${year}`
  }

  /** Whether the view shows times on a 24-hour clock. 12-hour unless the viewer chose 24. */
  _use24() {
    try {
      return window.localStorage.getItem('ryton-clock') === '24'
    } catch (error) {
      return false
    }
  }

  /**
   * A clock time as the viewer reads it: "4:30 PM", or "16:30" on a 24-hour
   * clock. ``both`` gives the 12-hour words even on a 24-hour clock, for the search.
   */
  _t(hhmm, both = false) {
    const match = /^(\d{1,2}):(\d{2})/.exec(String(hhmm || ''))
    if (!match) return hhmm || ''
    if (this._use24() && !both) return `${match[1].padStart(2, '0')}:${match[2]}`
    const h = Number(match[1])
    return `${((h + 11) % 12) + 1}:${match[2]} ${h < 12 ? 'AM' : 'PM'}`
  }

  _roomName(id) {
    const room = (this._data.rooms || []).find((r) => r.id === id)
    return room ? room.name : id
  }

  _entityName(id) {
    for (const room of this._data.rooms || []) {
      const found = room.entities.find((e) => e.entity_id === id)
      if (found) return found.name
    }
    return id
  }

  _automationName(id) {
    for (const list of [...Object.values(this._data.automations_by_day || {}), this._data.alongside || []]) {
      const found = list.find((a) => a.id === id)
      if (found) return found.name
    }
    return id
  }

  _dayName(id) {
    const found = (this._form.days || []).find((d) => d.day === id)
    if (found) return found.name
    const shown = (this._data.days || []).find((d) => d.day === id)
    return shown ? shown.day_name : id.replace(/__/g, ' on ').replace(/_/g, ' ')
  }

  _action(action) {
    if (action === null) return 'left as is'
    if (Array.isArray(action.set)) {
      // Settings of another kind of device: each one carries its own words.
      const { set, fade_seconds, ...own } = action
      const said = set.map((c) => (c && c.says) || String((c && c.service) || '').replace(/_/g, ' '))
      return [...(Object.keys(own).length ? [this._action(own)] : []), ...said].join(', ')
    }
    if (action.option !== undefined) return String(action.option)
    if (action.position !== undefined) return `${action.position}% open`
    if (action.when_on) return `${action.when_on === 'lower' ? 'dims' : 'brightens'} to ${action.brightness_pct}% if on`
    if (action.state === 'on') return action.brightness_pct !== undefined ? `on, ${action.brightness_pct}%` : 'on'
    return String(action.state)
  }

  _describe(change) {
    let what = change.kind
    if (change.kind === 'time') {
      const name = this._automationName(change.automation)
      if (change.time) {
        what = `${name} at ${this._t(change.time.at)}`
      } else {
        const m = Math.abs(change.shift_minutes)
        const h = Math.floor(m / 60)
        const by = [h ? `${h} ${h === 1 ? 'hour' : 'hours'}` : '', m % 60 || !h ? `${m % 60} minutes` : ''].filter(Boolean).join(' ')
        what = `${name} ${by} ${change.shift_minutes > 0 ? 'later' : 'earlier'} than usual`
      }
    } else if (change.kind === 'room') {
      const set = Object.entries(change.entities || {})
        .map(([id, action]) => `${this._entityName(id)} ${this._action(action)}`)
        .join(', ')
      const name = this._automationName(change.automation)
      if (change.suspend) what = `${name}: ${this._roomName(change.room)} left out, stays as before`
      else {
        what = `${name}: ${set || this._roomName(change.room)}`
        if (change.at) what += `, ${this._roomName(change.room)} at ${this._t(change.at.slice(0, 5))}`
      }
    } else if (change.kind === 'room_switch') {
      what = `${this._roomName(change.room)}: scheduling ${change.scheduling}`
    } else if (change.kind === 'shabbos') {
      what = change.week === 'late' ? 'Late Shabbos (at candle lighting)' : `Early Shabbos, starting at ${(change.start || {}).at ? this._t(change.start.at) : '?'}`
    } else if (change.kind === 'day_party') {
      what = `Day party: After day seuda at ${this._t(String(change.at || '').slice(0, 5))} in the day party rooms`
    } else if (change.kind === 'day_as' && change.day === 'shabbos_hagadol') {
      what = 'This Shabbos runs like Shabbos Hagadol'
    } else if (change.kind === 'day_as') {
      what = "Runs the Sunday schedule (on a Friday, Late Morning/Holiday)"
    } else if (change.kind === 'simcha') {
      what = change.at ? `Night party: Night at ${this._t(change.at.slice(0, 5))} in the night party rooms` : 'Night party: a later Night'
    }
    const dates =
      change.from === change.until ? this._date(change.from) : `${this._date(change.from)} to ${this._date(change.until)}`
    const days = change.days === 'all' ? '' : `, only on ${change.days.map((d) => this._dayName(d)).join(', ')}`
    return { what, when: `${dates}${days}`, details: this._changeDetails(change) }
  }

  /**
   * More about a change in place: the rooms it is for, the days its
   * automation runs on in those dates, and what it was changed from. All of
   * it is read off what the house sent; a line the house did not send the
   * facts for is left out.
   */
  _changeDetails(change) {
    const lines = []
    const week = this._data.days || []
    const year = (this._year && this._year.days) || week
    const inDates = (d) =>
      d.date >= change.from && d.date <= change.until && (change.days === 'all' || change.days.includes(d.day))
    const span = (list) => {
      const sorted = [...new Set(list)].sort()
      if (sorted.length === 0) return ''
      return sorted.length === 1 ? this._t(sorted[0]) : `between ${this._t(sorted[0])} and ${this._t(sorted[sorted.length - 1])}`
    }
    const rooms = (ids) => ids.map((id) => this._roomName(id)).join(', ')
    if (change.kind === 'time') {
      const rows = year.filter(inDates)
      const runs = rows
        .map((d) => ({ d, a: (d.automations || []).find((a) => a.id === change.automation) }))
        .filter((x) => x.a)
      if (change.days === 'all') {
        const names = [...new Set(runs.map((x) => x.d.day_name).filter(Boolean))]
        if (names.length > 0) lines.push(`On: ${names.join(', ')}`)
      }
      const moved = runs.filter((x) => x.a.usual)
      if (moved.length > 0) {
        lines.push(`Changed from ${span(moved.map((x) => x.a.usual.slice(11, 16)))} to ${span(moved.map((x) => x.a.time.slice(11, 16)))}`)
      }
      if (runs.length > 0) lines.push(`Will run ${runs.length} ${runs.length === 1 ? 'time' : 'times'} in these dates`)
    } else if (change.kind === 'room') {
      lines.push(`Room: ${this._roomName(change.room)}`)
      const row = week.find((d) => d.date === change.from)
      const base = row && (row.automations || []).find((a) => a.id === change.automation)
      if (row && row.day_name) lines.push(`On: ${row.day_name}`)
      if (base) {
        const had = (base.usual_actions || base.actions || {})[change.room] || {}
        const ids = change.suspend ? Object.keys(had) : Object.keys(change.entities || {})
        const was = ids.map((id) => `${this._entityName(id)} ${had[id] ? this._action(had[id]) : 'left as is'}`)
        if (was.length > 0) lines.push(`Changed from: ${was.join(', ')}`)
        if (change.at) lines.push(`Usual time: ${this._t(base.time.slice(11, 16))}`)
      }
    } else if (change.kind === 'shabbos') {
      const s = this._data.shabbos
      if (s && s.date >= change.from && s.date <= change.until) {
        if (change.week === 'late' && s.start) lines.push(`Changed from: Shabbos starting at ${this._t(s.start.slice(11, 16))}`)
        else if (change.week !== 'late' && s.candle_lighting) lines.push(`Changed from: candle lighting, ${this._t(s.candle_lighting.slice(11, 16))}`)
      }
    } else if (change.kind === 'day_party') {
      const ids = this._data.day_party_rooms || []
      if (ids.length > 0) lines.push(`Rooms: ${rooms(ids)}`)
      const row = week.find((d) => d.date === change.from)
      const after = row && (row.automations || []).find((a) => a.id === 'after_day_seuda')
      if (row && row.day_name) lines.push(`On: ${row.day_name}`)
      if (after) lines.push(`Changed from: After day seuda at ${this._t(after.time.slice(11, 16))}`)
    } else if (change.kind === 'simcha') {
      const ids = this._data.simcha_rooms || []
      if (ids.length > 0) lines.push(`Rooms: ${rooms(ids)}`)
      const nights = week.filter((d) => d.date >= change.from && d.date <= change.until && d.night_usual)
      if (nights.length > 0) lines.push(`Changed from: Night at ${span(nights.map((d) => d.night_usual.slice(11, 16)))}`)
    }
    return lines
  }

  // --- drawing -------------------------------------------------------------

  /**
   * Every section's heading sits above its box, not inside it. A box that
   * starts with its heading (or a heading row) gets it moved out above it;
   * the heading and the box are kept together, under the box's own id.
   */
  _headingsOutside() {
    for (const card of this.shadowRoot.querySelectorAll('main section.card')) {
      if (card.closest('.popup')) continue
      const first = card.firstElementChild
      if (!first) continue
      const isHeading =
        first.tagName === 'H2' ||
        (first.matches('.row.between, .day-title') && first.firstElementChild && first.firstElementChild.tagName === 'H2')
      if (!isHeading) continue
      const group = document.createElement('div')
      group.className = 'card-group'
      card.before(group)
      first.classList.add('card-head')
      group.append(first, card)
      if (card.id) {
        group.id = card.id
        card.removeAttribute('id')
      }
      // A box left with nothing in it is not drawn.
      if (!card.firstElementChild) card.remove()
    }
  }

  _render() {
    this._calShown = [] // the calendars this drawing shows
    const tabs = [
      ['quick', 'Settings'],
      ['rooms', 'Room Settings'],
      // Only in a house that runs climate.
      ...(this._data && this._data.climate ? [['climate', 'Climate']] : []),
      ['upcoming', 'Upcoming'],
      ['history', 'History'],
    ]
    let body = '<div class="card"><p class="muted">Loading…</p></div>'
    if (this._data && !this._data.ready) {
      body = '<div class="card"><p>This home has no schedule yet.</p></div>'
    } else if (this._data) {
      if (this._tab === 'climate' && !this._data.climate) this._tab = 'quick'
      body = { upcoming: () => this._upcoming(), changes: () => this._changes(), quick: () => this._quickTab(), rooms: () => this._rooms(), climate: () => this._climateTab(), history: () => this._history() }[this._tab]()
      if (['quick', 'rooms', 'climate', 'upcoming'].includes(this._tab)) body += this._popupHtml()
    }
    const message = this._message
      ? `<p class="${this._message.error ? 'error' : 'notice'}" role="status">${esc(this._message.error || this._message.notice)}</p>`
      : ''
    // Drawing again keeps the place on the page, so nothing jumps back to the top.
    // Another tab, room or entity starts at the top.
    const page = `${this._tab}|${this._at.room}|${this._at.entity}`
    const before = this.shadowRoot.querySelector('.scroll')
    const keep = before && this._page === page ? before.scrollTop : 0
    this._page = page
    this.shadowRoot.innerHTML = `
      <style>${STYLE}</style>
      <div class="bar"><ha-menu-button></ha-menu-button><span>Ryton Home Automations</span></div>
      <div class="scroll">
        <div class="tabs" role="tablist">
          ${tabs.map(([id, name]) => `<button class="tab" role="tab" aria-selected="${this._tab === id}" data-do="tab" data-id="${id}">${name}</button>`).join('')}
        </div>
        <main>${message}${body}</main>
      </div>`
    this._headingsOutside()
    const after = this.shadowRoot.querySelector('.scroll')
    if (after && keep) after.scrollTop = keep
    const button = this.shadowRoot.querySelector('ha-menu-button')
    if (button) {
      button.hass = this._hass
      button.narrow = this._narrow
    }
  }

  /** What each automation came to after the house checked it, newest first. */
  _history() {
    const rows = (this._data.history || [])
      .map((h) => {
        const failing = h.failing || []
        const when = `${this._date(h.at.slice(0, 10))} ${this._t(h.at.slice(11, 16))}`
        let result
        if (h.error) result = `<span class="state off">${esc(h.error)}</span>`
        else if (failing.length === 0)
          result = `<span class="state on">${h.total ? `All ${h.total} set and checked` : 'Nothing to set'}</span>`
        else
          result = `<span class="state off">${failing.length} of ${h.total} did not reach their state</span>
            <div class="muted">${failing.map((line) => esc(this._failingLine(line))).join('<br>')}</div>`
        return `
          <div class="auto">
            <span class="time">${esc(when)}</span>
            <span class="auto-name">${esc(h.name)}</span>
            <div class="lines">${result}</div>
          </div>`
      })
      .join('')
    return `
      <section class="card">
        <h2>History</h2>
        <p class="muted">Each automation, after it runs, with the result of the house's final check of every entity it set.</p>
        <div>${rows || '<p class="muted">Nothing has run yet.</p>'}</div>
      </section>`
  }

  /** A failing line, "light.x: its state is off", with the entity's name. */
  _failingLine(line) {
    const cut = line.indexOf(': ')
    return cut < 0 ? line : `${this._entityName(line.slice(0, cut))}: ${line.slice(cut + 2)}`
  }

  /** Reads the coming year from the house, at most every ten minutes. */
  async _loadYear() {
    if (this._yearLoading || (this._year && Date.now() - this._yearAt < 600000)) return
    this._yearLoading = true
    try {
      if (!this._year) {
        // This month and the next come first, so the calendar is there at once.
        const today = this._data.today
        const [y, m] = today.split('-').map(Number)
        const near = new Date(y, m + 1, 0).getDate() + new Date(y, m, 0).getDate() - Number(today.slice(8)) + 1
        this._year = await this._hass.callWS({ type: `${DOMAIN}/year`, days: near })
        this._yearPart = true
        this._render()
      }
      this._year = await this._hass.callWS({ type: `${DOMAIN}/year` })
      this._yearPart = false
      this._yearAt = Date.now()
    } catch (error) {
      this._message = { error: `The coming year could not be read: ${error.message || error}` }
    }
    this._yearLoading = false
    this._render()
  }

  /** One date in full: from the view's own days where it has it, otherwise asked of the house. */
  _dayFull(date) {
    const near = (this._data.days || []).find((d) => d.date === date)
    if (near) return near
    if (this._dayDetail[date]) return this._dayDetail[date]
    if (this._hass && !this._dayDetail[`loading:${date}`]) {
      this._dayDetail[`loading:${date}`] = true
      this._hass
        .callWS({ type: `${DOMAIN}/day`, date })
        .then((answer) => {
          this._dayDetail[date] = (answer.days || [])[0] || { date, automations: [] }
          this._render()
        })
        .catch(() => {
          this._dayDetail[date] = { date, automations: [], error: true }
          this._render()
        })
    }
    return null
  }

  /** The Upcoming tab: the coming year as a calendar, a search, and the chosen date below. */
  _upcoming() {
    if (this._hass) this._loadYear()
    const today = this._data.today
    const year = (this._year && this._year.days) || []
    const byDate = new Map(year.map((d) => [d.date, d]))
    const first = today.slice(0, 7)
    // While only the first two months are read, the rest of the year can still be paged to.
    const lastDate = year.length && !this._yearPart ? year[year.length - 1].date : addDays(today, 365)
    const last = lastDate.slice(0, 7)
    const readTo = year.length ? year[year.length - 1].date : ''
    const shown = this._upMonth && this._upMonth >= first && this._upMonth <= last ? this._upMonth : first
    const chosen = this._upDate || today
    const [y, m] = shown.split('-').map(Number)
    const monthFirst = `${shown}-01`
    const daysIn = new Date(y, m, 0).getDate()
    const lead = weekdayOf(monthFirst)
    const name = new Date(`${monthFirst}T12:00:00`).toLocaleDateString(undefined, { month: 'long', year: 'numeric' })
    const step = (by) => {
      const d = new Date(y, m - 1 + by, 1)
      return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`
    }
    const plain = new Set(['Weekday', 'Sunday', 'Friday', 'Shabbos'])
    const cells = []
    for (let i = 0; i < lead; i += 1) cells.push('<span class="ycell empty"></span>')
    for (let n = 1; n <= daysIn; n += 1) {
      const iso = `${shown}-${String(n).padStart(2, '0')}`
      const d = byDate.get(iso)
      const list = d ? d.automations : []
      const inRange = iso >= today && iso <= lastDate
      const cls = ['ycell', iso === today ? 'today' : '', iso === chosen ? 'chosen' : '', inRange ? '' : 'out'].filter(Boolean).join(' ')
      const lines = list
        .slice(0, 3)
        .map((a) => `<span class="yline">${esc(this._t(a.time.slice(11, 16)))} ${esc(a.name)}</span>`)
        .join('')
      cells.push(`
        <button type="button" class="${cls}" data-do="up-day" data-id="${iso}" ${inRange ? '' : 'disabled'} aria-label="${esc(this._date(iso, true))}${d ? `, ${esc(d.day_name)}, ${list.length} automations` : ''}">
          <span class="ynum">${n}</span>
          ${d && !plain.has(d.day_name) ? `<span class="ytag">${esc(d.day_name)}</span>` : ''}
          <span class="ylines">${lines}${list.length > 3 ? `<span class="yline more">+${list.length - 3} more</span>` : ''}</span>
          ${list.length ? `<span class="ycount">${list.length}</span>` : ''}
        </button>`)
    }
    const dows = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Shabbos'].map((d) => `<span class="ydow">${d}</span>`).join('')
    const away = this._data.away
      ? `<div class="card"><p><strong>Away mode is on: ${esc(this._data.away.name)}.</strong> What is listed is what runs while it is on.</p></div>`
      : ''
    const full = this._dayFull(chosen)
    const detail = full
      ? this._upDayCard(full)
      : `<section class="card"><h2>${esc(this._date(chosen, true))}</h2><p class="muted">Reading this date from the house…</p></section>`
    return `
      <h1 class="page-title">Upcoming Schedules</h1>
      <p class="muted section-note">A calendar of all the upcoming schedules and settings. Tap any day to edit its schedules, or to change a schedule for a range of days.</p>
      ${away}
      <section class="card">
        <div class="field">
          <label for="up-search"><strong>Search the coming year</strong></label>
          <input id="up-search" type="search" data-search="" value="${esc(this._search)}" placeholder="Automation, day, date or time, as: night shabbos 23:30" autocomplete="off">
        </div>
        <div id="up-results">${this._searchResults()}</div>
      </section>
      <section class="card">
        <div class="month-head">
          <button type="button" class="btn ghost" data-do="up-month" data-id="${step(-1)}" ${shown <= first ? 'disabled' : ''} aria-label="Month before">‹</button>
          <h2>${esc(name)}</h2>
          <button type="button" class="btn ghost" data-do="up-month" data-id="${step(1)}" ${shown >= last ? 'disabled' : ''} aria-label="Month after">›</button>
        </div>
        ${!this._year ? '<p class="muted">Reading the coming year from the house…</p>' : this._yearPart && `${shown}-01` > readTo ? '<p class="muted">Reading the rest of the year from the house…</p>' : ''}
        <div class="ygrid">${dows}${cells.join('')}</div>
        <p class="muted">Temporary changes are already included. Tap a date to see its automations below.</p>
      </section>
      ${detail}`
  }

  /** One date, each automation by its time and name; one opens to the rooms, a room to what it does there. */
  _upDayCard(day) {
    const rooms = this._data.rooms || []
    const today = this._data.today
    const lines = (day.automations || [])
      .filter((a) => !a.past || day.date === today)
      .map((a) => {
        const key = `${day.date}|${a.id}`
        const open = Boolean(this._upOpen[key])
        const touched = new Map((a.rooms || []).map((r) => [r.room, r]))
        // What it does in a room: each entity on a line of its own.
        const what = (roomId, r) => {
          const sets = (a.sets || []).filter((s) => s.room === roomId)
          return sets.length
            ? sets.map((s) => `<div><strong>${esc(this._entityName(s.entity))}</strong><span class="up-set">${esc(s.text)}</span></div>`).join('')
            : `<div><span>${esc(r.text)}</span></div>`
        }
        // The kind of day goes with the name, as "Night (Weekday)"; not for one that runs alongside the day.
        const title = day.day_name && !a.alongside ? `${a.name} (${day.day_name})` : a.name
        const inside = open
          ? `<div class="up-rooms">${rooms
              .map((room) => {
                const r = touched.get(room.id)
                // A room it does not change is shown only where the tick box below asks for it.
                if (!r) return this._upAll ? `<div class="up-room off">${esc(room.name)}<span class="muted">Not changed</span></div>` : ''
                const roomKey = `${key}|${room.id}`
                const roomOpen = Boolean(this._upOpen[roomKey])
                return `
                  <div class="up-room-wrap">
                    <button type="button" class="up-room" data-do="up-open" data-id="${esc(roomKey)}" aria-expanded="${roomOpen}">
                      <span>${esc(room.name)}</span><span aria-hidden="true">${roomOpen ? '▴' : '▾'}</span>
                    </button>
                    ${roomOpen ? `<div class="up-what">${what(room.id, r)}</div>` : ''}
                  </div>`
              })
              .join('')}${
              rooms.some((room) => !touched.has(room.id))
                ? `<label class="check up-all"><input type="checkbox" data-do="up-all" ${this._upAll ? 'checked' : ''}> Show the rooms it does not change</label>`
                : ''
            }</div>`
          : ''
        const count = (a.rooms || []).length
        const changed = this._timeChangeOn(day, a.part_of || a.id)
        const change = a.past
          ? ''
          : `<span class="up-change"><button type="button" class="btn ghost" data-do="time-open" data-id="${esc(day.date)}" data-automation="${esc(a.part_of || a.id)}" ${this._busy ? 'disabled' : ''}>Change the time</button>${changed ? '<span class="tag">Time changed</span>' : ''}</span>`
        return `
          <div class="up-auto${a.past ? ' past' : ''}">
            <div class="up-line">
              <button type="button" class="up-head" data-do="up-open" data-id="${esc(key)}" aria-expanded="${open}">
                <span class="time">${esc(this._t(a.time.slice(11, 16)))}</span>
                <span class="auto-name">${esc(title)}</span>
              </button>
              ${change}
              <button type="button" class="up-head up-tail" data-do="up-open" data-id="${esc(key)}" aria-expanded="${open}" aria-label="${open ? 'Close' : 'Open'} ${esc(a.name)}">
                <span class="muted up-count">${count} ${count === 1 ? 'room' : 'rooms'} <span class="up-arrow" aria-hidden="true">${open ? '▴' : '▾'}</span></span>
              </button>
            </div>
            ${open ? `<p class="muted up-hint">Tap a room to see what happens in it when ${esc(a.name)} runs.</p>` : ''}
            ${inside}
          </div>`
      })
      .join('')
    return `
      <section class="card">
        <div class="day-title">
          <h2>${esc(this._date(day.date, true))}</h2>
          ${day.day_name ? `<span class="tag">${esc(day.day_name)}</span>` : ''}
          ${day.shabbos_start ? `<span class="tag">Shabbos starts ${esc(this._t(day.shabbos_start.slice(11, 16)))}</span>` : ''}
          ${day.as_sunday === 'holiday' ? `<span class="tag">${day.sunday_morning ? 'Late Morning/Holiday' : 'Legal holiday: Sunday schedule'}</span>` : ''}
          ${day.as_hagadol ? '<span class="tag">Like Shabbos Hagadol, by your choice</span>' : ''}
          ${day.as_sunday === 'client' ? `<span class="tag">${day.sunday_morning ? 'Late Morning/Holiday, by your choice' : 'Sunday schedule, by your choice'}</span>` : ''}
        </div>
        ${this._sundayChoice(day)}
        <div>${day.error ? '<p class="error">This date could not be read from the house.</p>' : lines || '<p class="muted">No automations on this date.</p>'}</div>
      </section>`
  }

  /** On a weekday or a Friday: the choice to run it as Sunday, or to go back. */
  _sundayChoice(day) {
    if (!day.can_be_sunday || day.date < this._data.today) return ''
    const off = this._busy ? 'disabled' : ''
    const today = day.date === this._data.today
    if (day.as_sunday === 'client') {
      const mine = (this._data.changes || []).find((c) => c.kind === 'day_as' && c.day === 'sunday' && c.from === day.date)
      if (!mine) return ''
      return `<div class="row"><button type="button" class="btn ghost" data-do="sunday-off" data-id="${esc(mine.id)}" ${off}>Back to the usual ${day.sunday_morning ? 'Friday Morning' : 'schedule'}</button></div>`
    }
    const words = day.sunday_morning || day.day === 'friday' || new Date(`${day.date}T12:00:00`).getDay() === 5
      ? 'Run Late Morning/Holiday on this Friday'
      : 'Run the Sunday schedule on this date'
    return `
      <div class="row"><button type="button" class="btn ghost" data-do="sunday-on" data-id="${esc(day.date)}" ${off}>${words}</button></div>
      ${today ? '<p class="muted">For today: what has already run will not run again.</p>' : ''}`
  }

  /** The client's time change that covers an automation on a date, if any. */
  _timeChangeOn(day, automation) {
    return (this._data.changes || []).find(
      (c) =>
        c.kind === 'time' &&
        c.automation === automation &&
        c.from <= day.date &&
        day.date <= c.until &&
        (c.days === 'all' || (day.day && c.days.includes(day.day))),
    )
  }

  /** Opens the box to change one automation's time, from the date tapped. */
  _openTimeEdit(date, automation) {
    const year = (this._year && this._year.days) || []
    const row = year.find((d) => d.date === date) || (this._data.days || []).find((d) => d.date === date) || {}
    const a = (row.automations || []).find((x) => x.id === automation) || {}
    this._edit = {
      date,
      automation,
      name: a.name || this._automationName(automation),
      alongside: (this._data.alongside || []).some((x) => x.id === automation),
      day: row.day || '',
      day_name: row.day_name || '',
      usual: a.time ? a.time.slice(11, 16) : '',
      mode: 'clock',
      clock: a.time ? a.time.slice(11, 16) : '',
      hours: 0,
      minutes: 30,
      direction: 'later',
      // The end date tapped. It does not get the change; ``until`` is the day before it.
      end: '',
      until: '',
      step: 'edit',
      error: '',
    }
    // Open on the month of the first date that can be the end date.
    this._cal['time-until'] = { month: addDays(date, 1).slice(0, 7) }
    this._popup = { kind: 'time' }
  }

  /** What the time change would do: how many times, and the old and new times. */
  _timeSummary() {
    const e = this._edit
    const year = (this._year && this._year.days) || []
    const runs = year
      .filter((d) => e.until && d.date >= e.date && d.date <= e.until && d.day === e.day)
      .map((d) => (d.automations || []).find((a) => a.id === e.automation))
      .filter(Boolean)
    const clocks = runs.map((a) => a.time.slice(11, 16))
    const span = (list) => {
      const sorted = [...new Set(list)].sort()
      if (sorted.length === 0) return '?'
      return sorted.length === 1 ? `at ${this._t(sorted[0])}` : `between ${this._t(sorted[0])} and ${this._t(sorted[sorted.length - 1])}`
    }
    const shift = (clock) => {
      const [h, m] = clock.split(':').map(Number)
      const by = this._shiftMinutes() * (e.direction === 'earlier' ? -1 : 1)
      const at = (((h * 60 + m + by) % 1440) + 1440) % 1440
      return `${String(Math.floor(at / 60)).padStart(2, '0')}:${String(at % 60).padStart(2, '0')}`
    }
    const now = e.mode === 'clock' ? (e.clock ? `at ${this._t(e.clock)}` : '?') : span(clocks.map(shift))
    return { count: runs.length, old: span(clocks), now }
  }

  /** How far the time is moved in the window that is open: its hours and minutes together. */
  _shiftMinutes() {
    const e = this._edit
    return Math.round(Number(e.hours) || 0) * 60 + Math.round(Number(e.minutes) || 0)
  }

  _timePopup() {
    const e = this._edit
    const title = e.day_name && !e.alongside ? `${e.name} (${e.day_name})` : e.name
    const sum = this._timeSummary()
    const kindOfDay = e.day_name || 'this kind of day'
    if (e.step === 'confirm') {
      const oneDay = e.until === e.date
      return `
        <h2>Confirm the change</h2>
        <div class="confirm-box">
          <p><strong>${esc(title)}</strong>, on ${esc(kindOfDay)} only.</p>
          <p>${
            oneDay
              ? `On <strong>${esc(this._date(e.date, true))}</strong> only.`
              : `From <strong>${esc(this._date(e.date, true))}</strong> up to, not including, <strong>${esc(this._date(e.end, true))}</strong>. The last date changed is ${esc(this._date(e.until, true))}.`
          }</p>
          <p>It will run <strong>${sum.count} ${sum.count === 1 ? 'time' : 'times'}</strong> in those days.</p>
          <p>Old time: <strong>${esc(sum.old)}</strong>. New time: <strong>${esc(sum.now)}</strong>.</p>
          <p>From ${esc(this._date(e.end, true))} it will run at its usual time again.</p>
        </div>
        <div class="row">
          <button class="btn" data-do="time-confirm" ${this._busy ? 'disabled' : ''}>Confirm</button>
          <button class="btn ghost" data-do="time-back" ${this._busy ? 'disabled' : ''}>Back</button>
        </div>`
    }
    return `
      <h2>Change the time: ${esc(title)}</h2>
      <p class="muted">From ${esc(this._date(e.date, true))}, on ${esc(kindOfDay)} only.</p>
      <p><strong>Choose the end date.</strong> The change will run from ${esc(this._date(e.date, true))} up to, not including, the end date: the end date itself will not be changed. For one day only, choose the next day, ${esc(this._date(addDays(e.date, 1), true))}.</p>
      ${this._calendar('time-until', {
        value: e.end,
        value_field: ['edit', 'end'],
        min: addDays(e.date, 1),
        label: 'End date',
      })}
      <fieldset>
        <label class="check"><input type="radio" name="time-mode" data-edit="mode" value="clock" ${e.mode === 'clock' ? 'checked' : ''}> At a clock time</label>
        ${e.mode === 'clock' ? `<div class="indent"><input type="time" data-edit="clock" value="${esc(e.clock)}" aria-label="The new time"></div>` : ''}
        <label class="check"><input type="radio" name="time-mode" data-edit="mode" value="shift" ${e.mode === 'shift' ? 'checked' : ''}> Earlier or later than ${esc(e.name)} (${e.usual ? esc(this._t(e.usual)) : '--:--'})</label>
        ${
          e.mode === 'shift'
            ? `<div class="indent row">
                <input type="number" min="0" max="12" data-edit="hours" value="${esc(e.hours)}" aria-label="Hours"> hours
                <input type="number" min="0" max="59" data-edit="minutes" value="${esc(e.minutes)}" aria-label="Minutes"> minutes
                <select data-edit="direction"><option value="earlier" ${e.direction === 'earlier' ? 'selected' : ''}>earlier</option><option value="later" ${e.direction === 'later' ? 'selected' : ''}>later</option></select>
              </div>`
            : ''
        }
      </fieldset>
      ${e.error ? `<p class="error" role="alert">${esc(e.error)}</p>` : ''}
      <div class="row">
        <button class="btn" data-do="time-save" ${this._busy ? 'disabled' : ''}>Save</button>
        <button class="btn ghost" data-do="popup-close">Cancel</button>
      </div>`
  }

  /**
   * The search over the coming year. Each word is looked for in the
   * automation's name, the day's name, the date and the time. First come
   * the automations every word is found in, then those only some are.
   */
  _searchResults() {
    const words = this._search.toLowerCase().split(/\s+/).filter(Boolean)
    if (words.length === 0) return ''
    if (!this._year || this._yearPart) return '<p class="muted">Reading the coming year from the house…</p>'
    const all = []
    const some = []
    for (const d of this._year.days || []) {
      const dateWords = [
        d.date,
        this._numeric(d.date),
        this._date(d.date, true),
        this._date(d.date),
      ].join(' ').toLowerCase()
      for (const a of d.automations) {
        const hay = `${a.name} ${d.day_name} ${dateWords} ${a.time.slice(11, 16)} ${this._t(a.time.slice(11, 16), true)}`.toLowerCase()
        const hits = words.filter((w) => hay.includes(w)).length
        if (hits === words.length) all.push([d, a])
        else if (hits > 0) some.push([d, a, hits])
      }
    }
    some.sort((x, y) => y[2] - x[2])
    const row = ([d, a]) => `
      <button type="button" class="line" data-do="up-day" data-id="${esc(d.date)}">
        <span><strong>${esc(this._t(a.time.slice(11, 16)))} ${esc(a.name)}</strong><span class="muted"><br>${esc(this._date(d.date, true))} · ${esc(d.day_name)}</span></span>
      </button>`
    const most = 60
    const part = (title, list) =>
      list.length
        ? `<h3>${title} (${list.length})</h3><div class="list">${list.slice(0, most).map(row).join('')}</div>${list.length > most ? `<p class="muted">The first ${most} are shown. Add a word to narrow it down.</p>` : ''}`
        : ''
    const found = part(words.length > 1 ? 'Matching every word' : 'Found', all) + (words.length > 1 ? part('Matching some of the words', some) : '')
    return found || '<p class="muted">Nothing in the coming year matches.</p>'
  }

  /** How many days ahead a room's schedule shows: 3, 7 or 14, three days unless chosen (Nosson, 14 December 2026). */
  _roomDays() {
    if (this._roomDaysChosen === undefined) {
      let kept = null
      try {
        kept = window.localStorage.getItem('ryton-room-days')
      } catch (error) {
        kept = null
      }
      this._roomDaysChosen = Number(kept) || 3
    }
    return [3, 7, 14].includes(this._roomDaysChosen) ? this._roomDaysChosen : 3
  }

  /** The coming days, each with its automations: all of them, or only what one room does. */
  _dayCards(only, links = true, editable = false) {
    // On a room's page, as many days ahead as chosen there.
    const last = editable ? addDays(this._data.today, this._roomDays() - 1) : null
    return (this._data.days || [])
      .filter((day) => last === null || day.date <= last)
      .map((day) => {
        const automations = day.automations
          .map((a) => {
            const lines = a.rooms.filter((r) => !only || r.room === only)
            // A room left out of an automation still shows, so it can be brought back.
            const leftOut =
              editable && lines.length === 0 && !a.part_of && this._roomChange(day.date, a.id, only, (c) => c.suspend)
            if (only && lines.length === 0 && !leftOut) return ''
            const base = a.part_of || a.id
            const button =
              editable && !a.past
                ? `<button class="btn ghost edit" data-do="room-edit-open" data-id="${esc(day.date)}" data-automation="${esc(base)}" data-room="${esc(only)}" ${this._busy ? 'disabled' : ''}>Edit / suspend</button>`
                : ''
            return `
              <div class="auto${a.past ? ' past' : ''}${button ? ' editable' : ''}">
                <span class="time">${esc(this._t(a.time.slice(11, 16)))}</span>
                <span class="auto-name">${esc(a.name)}${a.part_of ? ' <span class="tag">this room only</span>' : ''}</span>
                ${button}
                <div class="lines">
                  ${leftOut ? '<span class="left-out">Left out this time: the room will stay as the one before left it</span>' : ''}
                  ${lines.length === 0 && !leftOut ? '<span class="muted">Changes nothing</span>' : ''}
                  ${lines.map((r) => (links ? `<span><button class="room-link" data-do="room" data-id="${esc(r.room)}">${esc(r.name)}</button>: ${esc(r.text)}</span>` : `<span>${esc(r.text)}</span>`)).join('')}
                </div>
              </div>`
          })
          .join('')
        if (!automations.trim()) return ''
        // On a room's page each day opens and closes; today starts open.
        const open = !editable || (day.date in this._dayOpen ? this._dayOpen[day.date] : day.date === this._data.today)
        const off = day.rooms_off.length && !only
          ? `<p class="muted">Scheduling is off for: ${esc(day.rooms_off.map((r) => this._roomName(r)).join(', '))}</p>`
          : ''
        // On a room's page the days are parts of one section, each under a line.
        return `
          <${editable ? 'div class="day-part"' : 'section class="card"'}>
            ${
              editable
                ? `<button type="button" class="day-toggle" data-do="day-toggle" data-id="${esc(day.date)}" aria-expanded="${open}">
              <span class="day-title">
                <h2>${esc(this._date(day.date, true))}</h2>
                <span class="tag">${esc(day.day_name)}</span>
                ${day.shabbos_start ? `<span class="tag">Shabbos starts ${esc(this._t(day.shabbos_start.slice(11, 16)))}</span>` : ''}
              </span>
              <span aria-hidden="true">${open ? '▴' : '▾'}</span>
            </button>`
                : `<div class="day-title">
              <h2>${esc(this._date(day.date, true))}</h2>
              <span class="tag">${esc(day.day_name)}</span>
              ${day.shabbos_start ? `<span class="tag">Shabbos starts ${esc(this._t(day.shabbos_start.slice(11, 16)))}</span>` : ''}
            </div>`
            }
            ${open ? `${off}<div>${automations}</div>` : ''}
          </${editable ? 'div' : 'section'}>`
      })
      .join('')
  }

  _changeList(kinds) {
    const found = (this._data.changes || []).filter((c) => kinds.includes(c.kind))
    if (found.length === 0) return '<p class="muted">None at the moment.</p>'
    return found
      .map((change) => {
        const words = this._describe(change)
        return `
          <div class="item">
            <div><div><strong>${esc(words.what)}</strong></div><div class="muted">${esc(words.when)}</div>${(words.details || []).map((line) => `<div class="muted">${esc(line)}</div>`).join('')}</div>
            <button class="btn danger" data-do="remove" data-id="${esc(change.id)}" ${this._busy ? 'disabled' : ''}>Remove</button>
          </div>`
      })
      .join('')
  }

  _changes() {
    const f = this._form
    const today = this._data.today
    const dayChecks = f.days
      ? `<div class="field"><span class="muted">On which days? Untick the ones this should not touch.</span>
           <div class="checks">${f.days.map((d, i) => `<label><input type="checkbox" data-day="${i}" ${d.on ? 'checked' : ''}> ${esc(d.name)} (${d.dates.length})</label>`).join('')}</div></div>`
      : ''
    const chosenDays = (f.days || []).filter((d) => d.on).map((d) => d.day)
    const automations = []
    for (const day of chosenDays) {
      for (const a of (this._data.automations_by_day || {})[day] || []) {
        if (!automations.some((b) => b.id === a.id)) automations.push(a)
      }
    }
    for (const a of this._data.alongside || []) if (!automations.some((b) => b.id === a.id)) automations.push(a)
    const automationSelect = `
      <label class="field">Which automation
        <select data-form="automation">
          <option value="">Choose…</option>
          ${automations.map((a) => `<option value="${esc(a.id)}" ${f.automation === a.id ? 'selected' : ''}>${esc(a.name)}</option>`).join('')}
        </select>
      </label>`

    let detail = ''
    if (f.days) {
      detail = `
        ${automationSelect}
        <label class="field">Its time
          <select data-form="mode">
            <option value="clock" ${f.mode === 'clock' ? 'selected' : ''}>At a clock time</option>
            <option value="shift" ${f.mode === 'shift' ? 'selected' : ''}>Earlier or later than usual</option>
          </select>
        </label>
        ${
          f.mode === 'clock'
            ? `<label class="field">Time<input type="time" data-form="clock" value="${esc(f.clock)}"></label>
               <p class="muted">A time after midnight and before ${esc(this._data.rollover)} counts as the end of that night.</p>`
            : `<div class="row">
                 <input type="number" min="1" max="600" data-form="minutes" value="${esc(f.minutes)}" aria-label="Minutes">
                 <span>minutes</span>
                 <select data-form="direction" aria-label="Earlier or later">
                   <option value="later" ${f.direction === 'later' ? 'selected' : ''}>later</option>
                   <option value="earlier" ${f.direction === 'earlier' ? 'selected' : ''}>earlier</option>
                 </select>
                 <span>than usual</span>
               </div>`
        }`
    }

    return `
      <section class="card">
        <h2>Changes in place now</h2>
        ${this._changeList(['time', 'room'])}
      </section>
      <section class="card">
        <h2>Change a time</h2>
        <p class="muted">Change the time of an automation for the dates you choose. Then the house will go back to its schedule by itself.</p>
        <p class="muted">To stop one light or switch from being changed, open it under Room Settings.</p>
        ${this._calendar('change', {
          range: true,
          from: f.from,
          until: f.until,
          from_field: ['form', 'from'],
          until_field: ['form', 'until'],
          hint: 'Tap the first date, then the last. Tap one date twice for that date alone.',
        })}
        ${dayChecks}
        ${detail}
        <div class="row">
          <button class="btn" data-do="save" ${this._canSave() && !this._busy ? '' : 'disabled'}>Save the change</button>
          <button class="btn ghost" data-do="clear">Clear</button>
        </div>
      </section>`
  }

  _canSave() {
    const f = this._form
    if (!f.days || !f.from || !f.until || !f.days.some((d) => d.on) || !f.automation) return false
    return f.mode === 'clock' ? Boolean(f.clock) : Number(f.minutes) > 0
  }

  /** This Shabbos: whether it is early or late this week, as the house has it with the client's change. */
  _week() {
    // The house's own Friday: this week's until the day rollover after Friday night, then next week's.
    const friday = this._data.shabbos ? this._data.shabbos.date : this._friday()
    const sh = this._data.shabbos && this._data.shabbos.date === friday ? this._data.shabbos : null
    const mine = (this._data.changes || []).filter((c) => c.kind === 'shabbos' && c.from <= friday && friday <= c.until)
    const last = mine[mine.length - 1]
    const clock = (iso) => (iso ? iso.slice(11, 16) : '')
    let early = Boolean(sh && sh.early)
    let start = sh && sh.early ? clock(sh.start) : ''
    if (last && last.week === 'late') {
      early = false
      start = ''
    } else if (last && last.week === 'early') {
      early = true
      start = (last.start && last.start.at ? last.start.at : '').slice(0, 5)
    }
    return { friday, sh, mine, early, start, clock }
  }

  _shabbosCard() {
    const w = this._week()
    const { sh, clock } = w
    const facts = sh
      ? `<div class="facts">
           ${sh.plag ? `<span>Plag this Friday</span><strong>${esc(this._t(clock(sh.plag)))}</strong>` : ''}
           <span>Candle lighting</span><strong>${esc(this._t(clock(sh.candle_lighting)))}</strong>
           <span>Shkia this Friday</span><strong>${esc(this._t(clock(sh.shkia)))}</strong>
         </div>`
      : ''
    const by = w.mine.length > 0 ? 'You have set' : ''
    const state = w.early
      ? `<p>${by === 'You have set' ? 'You have set an <strong>early</strong> Shabbos this week' : 'Shabbos will be <strong>early</strong> this week'}, starting at <strong>${esc(w.start ? this._t(w.start) : '?')}</strong>.</p>`
      : `<p>${by === 'You have set' ? 'You have set a <strong>late</strong> Shabbos this week' : `There is no early Shabbos set this week${sh && sh.candle_lighting ? `. Candle lighting will be at <strong>${esc(this._t(clock(sh.candle_lighting)))}</strong>` : ''}`}.</p>`
    const off = this._busy ? 'disabled' : ''
    const buttons = w.early
      ? `<button class="btn" data-do="late" ${off}>Cancel early Shabbos</button>
         <button class="btn ghost" data-do="early-open" ${off}>Change the time</button>`
      : `<button class="btn" data-do="early-open" ${off}>Early this week</button>`
    return `
      <section class="card">
        <h2>Early Shabbos</h2>
        ${facts}
        ${state}
        <div class="row">${buttons}</div>
        <p class="muted">The change is for this week only.</p>
      </section>`
  }

  /**
   * The Shabbos before Shabbos Hagadol, in the week it ends: the client can
   * have it, and its Friday, run as Shabbos Hagadol. Shown only where the
   * house says that Shabbos is otherwise a regular one.
   */
  _hagadolSection() {
    const h = this._data.before_hagadol
    if (!h) return []
    const off = this._busy ? 'disabled' : ''
    const state = h.id
      ? '<p>You have set this Shabbos to run <strong>like Shabbos Hagadol</strong>.</p>'
      : '<p>This Shabbos will run as a <strong>regular Shabbos</strong>.</p>'
    const button = h.id
      ? `<button class="btn" data-do="hagadol-off" data-id="${esc(h.id)}" ${off}>Back to a regular Shabbos</button>`
      : `<button class="btn" data-do="hagadol-on" ${off}>Run this Shabbos like Shabbos Hagadol</button>`
    return [['q-hagadol', 'Shabbos before Shabbos Hagadol', `
      <section class="card">
        <h2>Shabbos before Shabbos Hagadol</h2>
        <p>Do you want the Shabbos Hagadol schedule to run this week (dining room already cleaned)?</p>
        ${state}
        <div class="row">${button}</div>
        <p class="muted">The change is for this week only.</p>
      </section>`]]
  }

  _earlyPopup() {
    const { sh, clock, start } = this._week()
    const at = this._popup.at !== undefined ? this._popup.at : start
    return `
      <h2>Early Shabbos this week</h2>
      <p>Enter the time Shabbos should start this week. All settings that run at candle lighting on a regular week (Shabbos modes etc.) will run at the time you enter instead.</p>
      ${
        sh
          ? `<div class="facts">
               <span>Plag this Friday</span><strong>${esc(this._t(clock(sh.plag)) || '?')}</strong>
               <span>Candle lighting</span><strong>${esc(this._t(clock(sh.candle_lighting)) || '?')}</strong>
               <span>Shkia this Friday</span><strong>${esc(this._t(clock(sh.shkia)) || '?')}</strong>
             </div>`
          : ''
      }
      <label class="field">Shabbos should start at<input type="time" data-popup="at" value="${esc(at)}"></label>
      <p class="muted">It will never be later than candle lighting.</p>
      <div class="row">
        <button class="btn" data-do="early-confirm" ${at && !this._busy ? '' : 'disabled'}>Confirm</button>
        <button class="btn ghost" data-do="popup-close">Cancel</button>
      </div>`
  }

  _nightPartyCard() {
    const q = this._quick
    const can = this._simchaCan()
    const suggested = String(this._data.simcha_time || '').slice(0, 5)
    const on = new Set(
      (this._data.changes || []).filter((c) => c.kind === 'simcha' && c.from === c.until).map((c) => c.from),
    )
    // One tap for each night meal of the coming week, at the suggested time.
    const taps = can
      ? (this._data.meals || [])
          .filter((m) => m.meal === 'night' && !on.has(m.date))
          .map(
            (m) => `<button class="btn ghost" data-do="night-tap" data-id="${esc(m.date)}" ${suggested && !this._busy ? '' : 'disabled'}>Night party ${esc(m.name)}${suggested ? `, until ${esc(this._t(suggested))}` : ''}</button>`,
          )
          .join('')
      : ''
    return `
      <section class="card">
        <h2>Night party</h2>
        ${this._simchaWords()}
        ${taps ? `<div class="row">${taps}</div>` : ''}
        ${this._nightParties()}
        ${
          can
            ? `<h3>Other dates</h3>
        ${this._calendar('night-party', {
          range: true,
          from: q.simchaFrom,
          until: q.simchaUntil,
          from_field: ['quick', 'simchaFrom'],
          until_field: ['quick', 'simchaUntil'],
          hint: 'Tap the first night, then the last. Tap one date twice for that night alone.',
          label: 'Nights',
        })}
        <div class="row bottom">
          <label class="field">Night at<input type="time" data-quick="simchaAt" value="${esc(this._simchaAt())}" aria-label="The time Night runs in the night party rooms"></label>
          <button class="btn" data-do="simcha" ${q.simchaFrom && this._simchaAt() && !this._busy ? '' : 'disabled'}>Turn on</button>
        </div>
        <p class="muted">The time must be later than the scheduled Night and before the next day's Morning. On a night when it is not, Night will run as usual.</p>`
            : ''
        }
      </section>`
  }

  /** The one switch for every gate and door that closes by itself. Shown only where the schedule has one. */
  _autoCloseSection() {
    const set = this._data.auto_close || {}
    const covers = set.covers || []
    if (!covers.length) return []
    const on = set.on !== false
    const wait = (seconds) => {
      const whole = Math.round(seconds)
      return whole % 60 === 0 && whole >= 60
        ? `${whole / 60} minute${whole === 60 ? '' : 's'}`
        : `${whole} second${whole === 1 ? '' : 's'}`
    }
    return [['q-close', 'Close after opening', `<section class="card">
        <h2>Close after opening</h2>
        <p><strong>${on ? 'On' : 'Off'}.</strong> ${on ? 'Each of these is closed by itself after it is opened:' : 'None of these is closed by itself now:'}</p>
        ${covers.map((c) => `<div class="muted">${esc(c.name)}, after ${esc(wait(c.seconds))}</div>`).join('')}
        <div class="row">
          <button class="btn" data-do="auto-close" data-to="${on ? 'off' : 'on'}" ${this._busy ? 'disabled' : ''}>Turn closing after opening ${on ? 'off' : 'on'}</button>
        </div>
        <p class="muted">This is one switch for the whole house, and it will stay until it is changed here.</p>
      </section>`]]
  }

  /**
   * The presets and the warmer/cooler button of the house (neither given), of
   * one room, or of a device tied to no room, as a central zone.
   */
  _climateSet(c, room, device = '') {
    const off = this._busy ? 'disabled' : ''
    const client = c.client || {}
    const key = room || device
    const own = key ? (client.rooms || {})[key] || {} : {}
    // With no choice of the client's, the one set up in the form shows.
    const setUp = (c.set_up ? (key ? (c.set_up.rooms || {})[key] : c.set_up.house) : null) || {}
    const heat = (key ? own.heat : client.house_heat) || ''
    const cool = (key ? own.cool : client.house_cool) || ''
    const button = Math.round(Number(key ? own.button : client.house_button) || 0)
    const most = Number(c.button_most) || 3
    const where = `data-room="${esc(room || '')}" data-device="${esc(device)}"`
    const preset = (which, label, chosen) => {
      const usual = setUp[which]
      const listed = (c.presets || []).some((p) => p.id === usual)
      // One set up as none of these: the installer's own, or devices that differ.
      const other = listed ? '' : `<option value="" ${chosen ? '' : 'selected'}>${usual === 'custom' ? 'Custom' : usual ? esc(usual) : 'As set up'}</option>`
      // Choosing the one set up is going back to it.
      return `
      <label class="field">${label}
        <select data-climate-preset="${which}" ${where} ${off}>
          ${other}
          ${(c.presets || []).map((p) => `<option value="${p.id === usual ? '' : esc(p.id)}" ${(chosen || usual) === p.id ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}
        </select>
      </label>`
    }
    const stands = button === 0 ? '0°' : `${button > 0 ? '+' : '−'}${Math.abs(button)}°`
    const step = (to, sign, label) =>
      `<button class="btn ghost climate-sign" data-do="climate-button" ${where} data-to="${to}" aria-label="${label}" title="${label}" ${this._busy || Math.abs(to) > most ? 'disabled' : ''}>${sign}</button>`
    return `<div class="climate-set">
        ${preset('heat', 'Heating', heat)}
        ${preset('cool', 'Cooling', cool)}
        <div class="climate-fine">
          <span class="climate-fine-title">Fine tuning</span>
          <div class="climate-step">${step(button - 1, '−', 'Cooler')}<strong aria-live="polite">${stands}</strong>${step(button + 1, '+', 'Warmer')}</div>
        </div>
      </div>`
  }

  /** The warmer morning: one switch for the whole house. */
  _climateWakeUp(c) {
    const on = Boolean((c.client || {}).wake_up)
    const by = c.unit === '°C' ? '1°' : '2°'
    return `<div class="climate-wake">
        <div class="row between">
          <strong>Warmer mornings</strong>
          <span class="${on ? 'state on' : 'muted'}">${on ? 'On' : 'Off'}</span>
        </div>
        <p class="muted">People are colder when they wake up. With this on, bedrooms and living areas are kept ${by} warmer until 45 minutes after Morning: more heat in winter, less air conditioning in summer. It will stay as it is until you change it here: it has no end date.</p>
        <button class="btn" data-do="climate-wake" data-to="${on ? 'off' : 'on'}" ${this._busy ? 'disabled' : ''}>Turn warmer mornings ${on ? 'off' : 'on'}</button>
      </div>`
  }

  /** One climate device: where it stands, and Suspend or Resume. */
  _climateDevice(c, d) {
    const off = this._busy ? 'disabled' : ''
    const until = (iso) => (iso.slice(0, 10) === this._data.today ? this._t(iso.slice(11, 16)) : this._moment(iso))
    const degrees = (n) => `${Math.round(n * 10) / 10} ${c.unit || ''}`
    const has = (n) => n !== null && n !== undefined
    let words
    if (d.state === 'suspended') {
      words = d.until ? `Suspended until ${esc(until(d.until))}.` : 'Suspended until you resume it.'
    } else if (d.state === 'paused') {
      words = `Changed by hand. It will be left alone until ${esc(until(d.until || ''))}.`
    } else if (d.state === 'unavailable') {
      words = 'It is not answering.'
    } else {
      const parts = []
      if (d.state === 'away') parts.push('Away or not in use.')
      else if (has(d.heat) && has(d.cool) && !['fan', 'humidifier', 'dehumidifier'].includes(d.kind)) parts.push(`Heats to ${esc(degrees(d.heat))}, cools to ${esc(degrees(d.cool))}.`)
      if (d.text) parts.push(`Now: ${esc(d.text)}.`)
      if (d.night && d.state !== 'away') parts.push('At night.')
      if (d.waking && d.state !== 'away') parts.push('Warmer for the morning.')
      if (d.own_sensor) parts.push("Running on its own sensor: the room's is not answering.")
      words = parts.join(' ') || 'Waiting for its first reading.'
    }
    const held = d.state === 'suspended' || d.state === 'paused'
    return `<div class="climate-device">
        <div><strong>${esc(d.name)}</strong><div class="muted">${words}</div></div>
        ${
          held
            ? `<button class="btn" data-do="climate-resume" data-id="${esc(d.entity)}" ${off}>Resume</button>`
            : `<button class="btn ghost" data-do="climate-open" data-id="${esc(d.entity)}" ${off}>Suspend</button>`
        }
      </div>`
  }

  /** The Climate tab: the house's presets and buttons, then every room with climate, floor by floor. */
  _climateTab() {
    const c = this._data.climate
    const degrees = (n) => `${Math.round(n * 10) / 10} ${c.unit || ''}`
    const known = c.outdoor !== null && c.outdoor !== undefined
    const outdoor = !c.has_source
      ? ''
      : known
        ? `<p class="muted">Outdoors: ${esc(degrees(c.outdoor))}.</p>`
        : '<p class="muted">There is no reading of the outdoor temperature now.</p>'
    const devices = c.devices || []
    // The floors and rooms in the order of the Room Settings page.
    const floors = []
    for (const room of this._data.rooms || []) {
      const own = devices.filter((d) => d.room === room.id)
      if (!own.length) continue
      const name = room.floor || 'Other rooms'
      let floor = floors.find((f) => f.name === name)
      if (!floor) floors.push((floor = { name, rooms: [] }))
      floor.rooms.push({ id: room.id, name: room.name, devices: own })
    }
    // A room the house's room list does not have, as one with nothing scheduled in it.
    const listed = new Set(floors.flatMap((f) => f.rooms.map((r) => r.id)))
    const others = []
    for (const d of devices) {
      if (!d.room || listed.has(d.room)) continue
      let room = others.find((r) => r.id === d.room)
      if (!room) others.push((room = { id: d.room, name: d.room_name || d.room, devices: [] }))
      room.devices.push(d)
    }
    if (others.length) {
      let floor = floors.find((f) => f.name === 'Other rooms')
      if (!floor) floors.push((floor = { name: 'Other rooms', rooms: [] }))
      floor.rooms.push(...others)
    }
    const loose = devices.filter((d) => !d.room)
    const off = this._data.rooms_off || []
    const room = (r) => `
      <div class="climate-room">
        <div class="row between">
          <h3>${esc(r.name)}</h3>
          ${off.includes(r.id) ? '<span class="state off">Scheduling off</span>' : ''}
        </div>
        ${this._climateSet(c, r.id)}
        ${r.devices.map((d) => this._climateDevice(c, d)).join('')}
      </div>`
    const sections = [
      ['c-house', 'The house', `<section class="card">
        <h2>The house</h2>
        ${outdoor}
        ${this._climateSet(c, '')}
        ${this._climateWakeUp(c)}
        <p class="muted">The house's choices move every room that has none of its own. Each one will stay until you change it back here: it has no end date.</p>
        <p class="muted">The temperatures are worked out from the weather and the time of day. A room given a preset of its own is moved only by its own fine tuning. A change at the thermostat is left alone for a while, and Suspend leaves a device alone for as long as you choose.</p>
      </section>`],
      ...loose.map((d, n) => [`c-zone-${n}`, d.name, `<section class="card">
        <h2>${esc(d.name)}</h2>
        <p class="muted">It is in no one room. Its fine tuning moves it besides the house's.</p>
        ${this._climateSet(c, '', d.entity)}
        ${this._climateDevice(c, d)}
      </section>`]),
      ...floors.map((floor, n) => [`c-floor-${n}`, floor.name, `<section class="card">
        <h2>${esc(floor.name)}</h2>
        <div class="climate-rooms">${floor.rooms.map(room).join('')}</div>
      </section>`]),
    ]
    return this._withNav('Climate', sections)
  }

  /** A room's own page: its presets, its Warmer and Cooler, and its climate devices. */
  _roomClimate(room) {
    const c = this._data.climate
    const devices = c ? (c.devices || []).filter((d) => d.room === room.id) : []
    if (!devices.length) return ''
    return `<section class="card" id="sec-climate">
        <h2>Climate</h2>
        <p class="muted">For this room only. Each choice will stay until you change it back here: it has no end date.</p>
        ${this._climateSet(c, room.id)}
        ${devices.map((d) => this._climateDevice(c, d)).join('')}
      </section>`
  }

  _climatePopup() {
    const p = this._popup
    const d = ((this._data.climate || {}).devices || []).find((other) => other.entity === p.entity)
    const hours = [1, 2, 3, 4, 6, 8, 12, 24, 48, 72]
    const label = (n) => (n < 24 ? `${n} hour${n === 1 ? '' : 's'}` : `${n / 24} day${n === 24 ? '' : 's'}`)
    return `
      <h2>Suspend ${esc(d ? d.name : '')}</h2>
      <p>Climate will leave it alone, and it will stay as it is set at the device. Nothing else in the house will change.</p>
      <label class="field">For how long
        <select data-popup="hours">
          <option value="" ${p.hours ? '' : 'selected'}>Until I resume it</option>
          ${hours.map((n) => `<option value="${n}" ${String(p.hours) === String(n) ? 'selected' : ''}>${label(n)}</option>`).join('')}
        </select>
      </label>
      <p class="muted">${p.hours ? 'Afterwards climate will set it again.' : 'This has no end date: climate will not set it again until you resume it.'}</p>
      <div class="row">
        <button class="btn" data-do="climate-suspend" ${this._busy ? 'disabled' : ''}>Confirm</button>
        <button class="btn ghost" data-do="popup-close">Cancel</button>
      </div>`
  }

  _quickTab() {
    const sections = [
      ['q-now', 'In place now', `<section class="card">
        <h2>In place now</h2>
        ${this._changeList(['shabbos', 'simcha', 'day_party', 'day_as', 'time', 'room'])}
      </section>`],
      ['q-shabbos', 'Early Shabbos', this._shabbosCard()],
      ...this._hagadolSection(),
      ['q-away', 'Away/Vacation Mode', this._awayCard()],
      ['q-meal', 'Away for a meal', this._mealCard()],
      ['q-night', 'Night party', this._nightPartyCard()],
      ['q-day', 'Day party', this._partyCard()],
      ...this._autoCloseSection(),
      ['q-clock', 'Clock', `<section class="card">
        <h2>Clock</h2>
        <p class="muted">How times are shown on these pages. The house itself keeps time on a 24-hour clock either way.</p>
        <div class="row">
          <label class="check"><input type="radio" name="clock" data-clock="12" ${this._use24() ? '' : 'checked'}> 12-hour (4:30 PM)</label>
          <label class="check"><input type="radio" name="clock" data-clock="24" ${this._use24() ? 'checked' : ''}> 24-hour (16:30)</label>
        </div>
        <p class="muted">This is kept on this device only.</p>
      </section>`],
    ]
    return this._withNav('Settings', sections)
  }

  /** A page of sections with a navigation of their headings, as on a room's page. */
  _withNav(title, sections, extra = '') {
    return `
      ${extra}
      <h1 class="page-title">${esc(title)}</h1>
      <div class="room-page">
        <nav class="room-nav" aria-label="Sections of this page">
          ${sections.map(([id, name]) => `<button type="button" data-do="jump" data-id="${id}">${esc(name)}</button>`).join('')}
        </nav>
        <div class="room-sections">
          ${sections.map(([id, , html]) => `<div id="${id}">${html}</div>`).join('')}
        </div>
      </div>`
  }

  _moment(iso) {
    return `${this._date(iso.slice(0, 10), true)} at ${this._t(iso.slice(11, 16))}`
  }

  /** Away mode: how it stands, and a tap to turn it on until Motzei or until a date. */
  _awayCard() {
    const data = this._data
    const now = data.away
    let state = '<p class="muted">Vacation mode is off. Everything is running as scheduled.</p>'
    if (now) {
      const which =
        now.run === 'rooms'
          ? `Only these rooms run: ${now.rooms.map((r) => this._roomName(r)).join(', ') || 'none'}. Everything else is off.`
          : now.run === 'off'
            ? 'Everything is off and nothing runs.'
            : `The "${now.name}" schedule is running.`
      state =
        now.by === 'client'
          ? `<p><strong>Away mode is on.</strong> ${esc(which)}</p>
             <p class="muted">${now.no_end ? 'It has no end date: it will stay on until you end it here.' : `Until ${esc(this._moment(now.ends_at))}.`} Then each room will go to where the regular schedule has it.</p>
             <div><button class="btn danger" data-do="end-away" ${this._busy ? 'disabled' : ''}>End vacation mode now</button></div>`
          : `<p><strong>Away mode is on.</strong> ${esc(which)}</p>
             <p class="muted">These dates are set up for this house every year. Choosing below will take over from them.</p>`
    }
    const off = this._busy ? 'disabled' : ''
    const home = data.away_home
    if (home) {
      state = home.on
        ? `<p><strong>You are home for now.</strong> The full schedule will run until ${esc(this._moment(home.ends_at))}. Then vacation mode (${esc(home.away_name)}) will be back on, with no end date.</p>
           <div class="row">
             <button class="btn danger" data-do="remove" data-id="${esc(home.id)}" ${off}>Go back to away mode now</button>
             <button class="btn danger" data-do="end-away" ${off}>End away mode</button>
           </div>`
        : `${state}
           <p><strong>Home planned:</strong> from ${esc(this._moment(home.starts_at))} until ${esc(this._moment(home.ends_at))} the full schedule will run, then vacation mode will be back on.</p>
           <div><button class="btn danger" data-do="remove" data-id="${esc(home.id)}" ${off}>Cancel the dates at home</button></div>`
    }
    const planned = data.away_planned
    if (planned) {
      state += `
        <p><strong>Planned vacation:</strong> ${esc(planned.name)}, from ${esc(this._moment(planned.starts_at))} ${planned.no_end ? 'with no end date' : `until ${esc(this._moment(planned.ends_at))}`}.</p>
        <div><button class="btn danger" data-do="remove" data-id="${esc(planned.id)}" ${off}>Cancel the planned vacation</button></div>`
    }
    return `
      <section class="card">
        <h2>Away/Vacation Mode</h2>
        <p class="muted">Set your home into this mode when you are away for any length of time, so that the lights, heating, cooling etc. won't run while you are away.</p>
        ${state}
        <div class="row">
          ${data.motzei ? `<button class="btn" data-do="away-open" data-to="motzei" ${off}>${esc(this._awayFor(data.motzei.name))}</button>` : ''}
          ${data.away_no_end ? `<button class="btn ghost" data-do="home-open" ${off}>Home for some dates</button>` : `<button class="btn ghost" data-do="away-open" data-to="date" ${off}>Away for some dates</button>`}
          <button class="btn ghost" data-do="away-open" data-to="none" ${off}>Away indefinitely</button>
        </div>
      </section>`
  }

  /** The rooms of the house by floor, as in the Rooms tab. */
  _floorsOf(rooms) {
    const floors = []
    for (const room of rooms) {
      const name = room.floor || 'Other rooms'
      let floor = floors.find((f) => f.name === name)
      if (!floor) floors.push((floor = { name, rooms: [] }))
      floor.rooms.push(room)
    }
    return floors
  }

  _awayPopup() {
    const data = this._data
    const a = this._away
    const rooms = data.rooms || []
    const presets = data.presets || []
    if (a.run !== '@home' && a.run !== 'off' && a.run !== 'rooms' && !presets.some((p) => p.id === a.run)) a.run = 'off'
    if (a.end === 'motzei' && !data.motzei) a.end = 'date'
    const ticked = a.rooms || []
    const roomChecks =
      a.run === 'rooms'
        ? `<div class="field"><span class="muted">Tick the rooms that will keep running their regular schedule. The others will be switched off.</span>
             ${this._floorsOf(rooms)
               .map(
                 (floor) => `
               ${(() => {
                 const open = (a.open || []).includes(floor.name)
                 const count = floor.rooms.filter((r) => ticked.includes(r.id)).length
                 return `
               <button type="button" class="drop" data-do="away-floor" data-id="${esc(floor.name)}" aria-expanded="${open}">
                 <span>${esc(floor.name)}</span>
                 <span class="muted">${count} of ${floor.rooms.length} ticked <span class="drop-arrow" aria-hidden="true">${open ? '▴' : '▾'}</span></span>
               </button>
               ${open ? `<div class="drop-list">${floor.rooms.map((r) => `<label><input type="checkbox" data-away-room="${esc(r.id)}" ${ticked.includes(r.id) ? 'checked' : ''}> ${esc(r.name)}</label>`).join('')}</div>` : ''}`
               })()}`,
               )
               .join('')}</div>`
        : ''
    // With a preset, climate keeps running in the rooms the preset has for it:
    // those chosen in the form, or every room the preset sets. The client does not choose.
    const awayPreset = a.run !== 'off' && a.run !== 'rooms' ? (data.presets || []).find((p) => p.id === a.run) : null
    const climateKept = []
    for (const d of (data.climate || {}).devices || []) {
      if (d.room && awayPreset && (awayPreset.climate_rooms || []).includes(d.room) && !climateKept.includes(d.room_name || d.room)) climateKept.push(d.room_name || d.room)
    }
    const climateChecks =
      awayPreset && data.climate
        ? `<p class="muted">${
            climateKept.length
              ? `Climate will keep running as usual in ${esc(climateKept.join(', '))}. In the other rooms heating and cooling will go to the away setting.`
              : 'Heating and cooling will go to the away setting in every room.'
          }</p>`
        : ''
    const until =
      a.end === 'motzei'
        ? `<p>Until <strong>${esc(data.motzei.name || 'Motzei Shabbos')}</strong>, ${esc(this._moment(data.motzei.ends_at))}. It will end an hour after havdalah.</p>`
        : a.end === 'none'
          ? '<p><strong>This has no end date.</strong> Away mode will stay on, Shabbos and Yom Tov included, until you end it here.</p>'
          : this._monthPicker()
    if (a.run === '@home') {
      return `
        <h2>Home for some dates</h2>
        <p class="muted">Vacation mode has no end date. Choose the dates you will be home: the full schedule will run on the chosen days, and then vacation mode will come back by itself.</p>
        ${this._calendar('away', {
          range: true,
          from: a.from,
          until: a.date,
          from_field: ['away', 'from'],
          until_field: ['away', 'date'],
          label: 'Home',
          hint: 'Tap the first date home, then the last. Starting today, the regular schedule will start as soon as you confirm; a later date will start at the beginning of that day. Away mode will be back at the end of the last date.',
        })}
        <div class="row">
          <button class="btn" data-do="start-away" ${!this._busy && a.date ? '' : 'disabled'}>Confirm</button>
          <button class="btn ghost" data-do="popup-close">Cancel</button>
        </div>`
    }
    const canStart =
      !this._busy && (a.end === 'motzei' ? Boolean(data.motzei) : a.end === 'none' || Boolean(a.date)) && (a.run !== 'rooms' || ticked.length > 0)
    return `
      <h2>Away/Vacation Mode</h2>
      <label class="field">While away
        <select data-away="run">
          <option value="off" ${a.run === 'off' ? 'selected' : ''}>Everything off</option>
          ${presets.map((p) => `<option value="${esc(p.id)}" ${a.run === p.id ? 'selected' : ''}>Run the "${esc(p.name)}" schedule</option>`).join('')}
          <option value="rooms" ${a.run === 'rooms' ? 'selected' : ''}>Only some rooms run</option>
        </select>
      </label>
      ${roomChecks}
      ${climateChecks}
      ${until}
      <p class="muted">${this._awayStarts()}</p>
      <div class="row">
        <button class="btn" data-do="start-away" ${canStart ? '' : 'disabled'}>Turn away mode on</button>
        <button class="btn ghost" data-do="popup-close">Cancel</button>
      </div>`
  }

  /**
   * A month to tap a date on, or the first and last date of a range. Dates
   * before ``min`` (today, unless given) cannot be chosen. ``value`` and
   * ``from``/``until`` name the field each date goes into, as
   * [dataset key, dataset value] of the field it takes the place of.
   */
  _calendar(id, opts) {
    this._calShown.push(id)
    const today = this._data.today
    const min = opts.min || today
    const was = this._cal[id] || {}
    this._cal[id] = { ...was, ...opts }
    const c = this._cal[id]
    const from = opts.range ? opts.from || '' : opts.value || ''
    const until = opts.range ? opts.until || from : from
    const shown = c.month || (from || today).slice(0, 7)
    const [year, month] = shown.split('-').map(Number)
    const first = `${shown}-01`
    const days = new Date(year, month, 0).getDate()
    const lead = weekdayOf(first)
    const name = new Date(`${first}T12:00:00`).toLocaleDateString(undefined, { month: 'long', year: 'numeric' })
    const step = (by) => {
      const d = new Date(year, month - 1 + by, 1)
      return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`
    }
    // A single date shades the days from today up to it; a range, the days within it.
    const shadeFrom = opts.range ? from : today
    const cells = []
    for (let i = 0; i < lead; i += 1) cells.push('<span></span>')
    for (let n = 1; n <= days; n += 1) {
      const iso = `${shown}-${String(n).padStart(2, '0')}`
      const chosen = from && (iso === from || iso === until)
      const within = from && shadeFrom <= iso && iso < until && !chosen
      const cls = [iso === today ? 'today' : '', chosen ? 'chosen' : '', within ? 'within' : ''].filter(Boolean).join(' ')
      cells.push(`<button type="button" class="${cls}" data-do="cal-day" data-cal="${esc(id)}" data-id="${iso}" ${iso < min ? 'disabled' : ''} aria-label="${esc(this._date(iso, true))}">${n}</button>`)
    }
    const dows = ['S', 'M', 'T', 'W', 'T', 'F', 'S'].map((d) => `<span class="dow">${d}</span>`).join('')
    let chosenWords = '<span class="muted">No date chosen yet.</span>'
    if (from && opts.range) {
      chosenWords =
        from === until
          ? `${esc(opts.label || 'Dates')}: <strong>${esc(this._date(from, true))}</strong>${c.picking ? ' <span class="muted">(tap the last date, or this one again)</span>' : ''}`
          : `${esc(opts.label || 'Dates')}: <strong>${esc(this._date(from, true))}</strong> to <strong>${esc(this._date(until, true))}</strong>`
    } else if (from) {
      chosenWords = `${esc(opts.label || 'Date')}: <strong>${esc(this._date(from, true))}</strong>`
    }
    return `
      <div class="month">
        ${opts.hint ? `<span class="muted">${esc(opts.hint)}</span>` : ''}
        <div class="month-head">
          <button type="button" class="btn ghost" data-do="cal-month" data-cal="${esc(id)}" data-id="${step(-1)}" ${shown <= min.slice(0, 7) ? 'disabled' : ''} aria-label="Month before">‹</button>
          <span>${esc(name)}</span>
          <button type="button" class="btn ghost" data-do="cal-month" data-cal="${esc(id)}" data-id="${step(1)}" aria-label="Month after">›</button>
        </div>
        <div class="month-grid">${dows}${cells.join('')}</div>
        <p>${chosenWords}</p>
      </div>`
  }

  /** A date tapped on a calendar goes into the field the calendar stands for. */
  async _calPick(id, iso) {
    const c = this._cal[id]
    if (!c) return
    const put = (field, value) => this._calPut(field, value)
    if (!c.range) return put(c.value_field, iso)
    // The first tap is the first date; the next, the last. A date before the first starts again.
    if (!c.picking || !c.from || iso < c.from) {
      c.picking = true
      await put(c.from_field, iso)
      return put(c.until_field, iso)
    }
    c.picking = false
    return put(c.until_field, iso)
  }

  _calPut(field, value) {
    return this._change({ target: { dataset: { [field[0]]: field[1] }, value, checked: false } })
  }

  /** A tap outside every calendar cancels what was chosen on the ones shown. */
  async _calCancel() {
    for (const id of [...(this._calShown || [])]) {
      const c = this._cal[id]
      if (!c || !(c.range ? c.from : c.value)) continue
      c.picking = false
      if (c.range) {
        await this._calPut(c.from_field, '')
        await this._calPut(c.until_field, '')
      } else await this._calPut(c.value_field, '')
    }
  }

  /** A month to tap the last date away on. Dates before today cannot be chosen. */
  /** When away mode will start, in words, from what is chosen in the pop-up. */
  _awayStarts() {
    const a = this._away
    const today = this._data.today
    if (a.end === 'date' && a.from_time) {
      const day = a.from || a.date
      return day ? `Away mode will start at ${esc(this._t(a.from_time))} on ${esc(this._date(day, true))}, or as soon as you turn it on if that has passed.` : 'Away mode will start at the time you entered.'
    }
    if (a.end === 'date' && a.from && a.from > today) return `Away mode will start at the beginning of ${esc(this._date(a.from, true))}.`
    return 'Away mode will start as soon as you turn it on.'
  }

  /** The button for away until the end of the coming Shabbos or Yom Tov: "Away for Shabbos". */
  _awayFor(motzei) {
    return `Away for ${String(motzei || 'Motzei Shabbos').replace(/^Motzei /, '')}`
  }

  _monthPicker() {
    const a = this._away
    return `${this._calendar('away', {
      range: true,
      from: a.from,
      until: a.date,
      from_field: ['away', 'from'],
      until_field: ['away', 'date'],
      label: 'Away',
      hint: 'Tap the first date away, then the last. Then enter the time it starts on the first date and the time it ends on the last.',
    })}
      <div class="row">
        <label class="field">Starts at<input type="time" data-away="from_time" value="${esc(a.from_time || '')}"></label>
        <label class="field">Ends at<input type="time" data-away="until_time" value="${esc(a.until_time || '')}"></label>
      </div>
      <p class="muted">With no start time, it starts as soon as you turn it on, or at the beginning of a later first date. With no end time, it ends at the end of the last date.</p>`
  }

  _mealCard() {
    const meals = this._data.meals || []
    const mealRows = meals
      .map((m) => {
        // A night meal belongs to the date it starts on: Friday night is listed under Friday.
        const label = `${m.name}, ${this._date(m.date, true)}${m.meal === 'night' ? ' night' : ''}`
        return `
          <div class="item">
            <div><strong>${esc(label)}</strong></div>
            <label class="homeaway">
              <span class="${m.out ? '' : 'on'}">Home</span>
              <input type="checkbox" role="switch" data-meal-date="${esc(m.date)}" data-meal="${esc(m.meal)}" data-out="${esc(m.out || '')}" ${m.out ? 'checked' : ''} ${this._busy ? 'disabled' : ''} aria-label="${esc(label)}: away for this meal">
              <span class="${m.out ? 'on' : ''}">Away</span>
            </label>
          </div>`
      })
      .join('')
    return `
      <section class="card">
        <h2>Away for a meal</h2>
        <p class="muted">The rooms set up for it will run differently for that meal. These are the meals of the coming week.</p>
        ${mealRows || '<p class="muted">No Shabbos or Yom Tov meals in the coming week.</p>'}
      </section>`
  }

  /** The client's change for one room of one automation on one date, made from its line. */
  _roomChange(date, automation, room, test = () => true) {
    return (this._data.changes || []).find(
      (c) => c.kind === 'room' && c.automation === automation && c.room === room && c.from === date && c.until === date && test(c),
    )
  }

  /** The automation of a date, and the entry of this room's own time where it has one. */
  _lineOf(date, automation, room) {
    const day = (this._data.days || []).find((d) => d.date === date)
    if (!day) return {}
    const base = day.automations.find((a) => a.id === automation && !a.part_of)
    const moved = day.automations.find((a) => a.part_of === automation && a.id.endsWith(`#room:${room}`))
    return { day, base, moved }
  }

  /** What each entity of a room was last set to before a moment, by the automations of the coming week. */
  _endsUpAs(room, before) {
    const found = {}
    for (const day of this._data.days || []) {
      for (const a of day.automations) {
        if (a.time >= before) continue
        for (const set of a.sets || []) {
          if (set.room === room) found[set.entity] = { text: set.text, when: `${a.name}, ${this._date(day.date)}` }
        }
      }
    }
    return found
  }

  _openRoomEdit(date, automation, room) {
    const { base, moved } = this._lineOf(date, automation, room)
    const usual = base ? base.time.slice(11, 16) : ''
    const was = this._roomChange(date, automation, room)
    const scheduled = { ...(((base || {}).actions || {})[room] || {}), ...(((moved || {}).actions || {})[room] || {}) }
    const ent = {}
    for (const e of this._roomEntities(room)) {
      const own = was && was.entities ? was.entities[e.entity_id] : undefined
      let mode = 'as'
      let bri = 100
      if (own === null) mode = 'leave'
      else if (own) {
        if (own.option !== undefined) mode = `option:${own.option}`
        else if (own.position !== undefined) mode = own.position > 0 ? 'open' : 'closed'
        else mode = own.state || 'as'
        if (own.brightness_pct !== undefined) bri = own.brightness_pct
      }
      ent[e.entity_id] = { mode, bri }
    }
    this._edit = {
      date,
      automation,
      room,
      usual,
      had: Boolean(was),
      changed: was && was.entities ? Object.keys(was.entities) : [],
      scheduled,
      suspend: Boolean(was && was.suspend),
      own: Boolean(was && was.at),
      at: was && was.at ? was.at.slice(0, 5) : usual,
      ent,
    }
    this._popup = { kind: 'room-edit' }
  }

  /** The entities of a room that can be set: not scenes. */
  _roomEntities(roomId) {
    const room = (this._data.rooms || []).find((r) => r.id === roomId)
    return room ? room.entities.filter((e) => !e.entity_id.startsWith('scene.') && !e.hidden && !e.reports) : []
  }

  /** The choices for one entity, as options of a select. */
  _entityChoices(e) {
    const domain = e.entity_id.split('.')[0]
    if (e.options) return e.options.map((o) => [`option:${o}`, o])
    if (domain === 'cover') return [['open', 'Open'], ['closed', 'Closed']]
    if (['light', 'switch', 'fan', 'input_boolean'].includes(domain)) return [['on', 'On'], ['off', 'Off']]
    return []
  }

  _roomEditPopup() {
    const d = this._edit
    const { base, moved } = this._lineOf(d.date, d.automation, d.room)
    const name = base ? base.name : this._automationName(d.automation)
    const fixed = new Set(
      [...((base || {}).sets || []), ...((moved || {}).sets || [])].filter((s) => s.room === d.room && s.fixed).map((s) => s.entity),
    )
    const words = (action) => (action ? this._action(action) : 'not set by this automation')
    const off = this._busy ? 'disabled' : ''
    let body
    if (d.suspend) {
      const before = (moved || base || {}).time || `${d.date}T${d.usual}`
      const was = this._endsUpAs(d.room, before)
      body = `
        <p class="muted">This room is left out of ${esc(name)} this time. Each entity will stay as the automation before left it:</p>
        ${this._roomEntities(d.room)
          .map((e) => {
            const w = was[e.entity_id]
            return `<div class="ent"><strong>${esc(e.name)}</strong><span>${w ? esc(w.text) : 'as it is now'}</span>${w ? `<span class="muted">Set by ${esc(w.when)}</span>` : ''}</div>`
          })
          .join('')}`
    } else {
      const rows = this._roomEntities(d.room)
        .map((e) => {
          const id = e.entity_id
          const x = d.ent[id] || { mode: 'as', bri: 100 }
          if (fixed.has(id)) {
            return `<div class="ent"><strong>${esc(e.name)}</strong><span class="muted">Set by a scene</span><span class="muted">A scene made in Home Assistant sets it, so it cannot be changed here.</span></div>`
          }
          // The scheduled words are only sure where the client's earlier change did not touch the entity.
          const asWords = d.changed.includes(id) ? 'As scheduled' : `As scheduled: ${words(d.scheduled[id])}`
          const choices = this._entityChoices(e)
            .map(([value, label]) => `<option value="${esc(value)}" ${x.mode === value ? 'selected' : ''}>${esc(label)}</option>`)
            .join('')
          const dim =
            x.mode === 'on' && e.dimmable
              ? `<label class="row muted">Brightness<input type="number" min="1" max="100" data-edit-bri="${esc(id)}" value="${esc(x.bri)}"> %</label>`
              : ''
          return `
            <div class="ent">
              <strong>${esc(e.name)}</strong>
              <select data-edit-ent="${esc(id)}" aria-label="${esc(e.name)}">
                <option value="as" ${x.mode === 'as' ? 'selected' : ''}>${esc(asWords)}</option>
                ${x.mode === 'leave' ? '<option value="leave" selected>Suspended: left as it is</option>' : ''}
                ${choices}
              </select>
              ${dim}
            </div>`
        })
        .join('')
      body = `
        <fieldset>
          <label class="check"><input type="radio" name="edit-time" data-edit="own" value="no" ${d.own ? '' : 'checked'}> At the usual time, ${esc(this._t(d.usual))}</label>
          <label class="check"><input type="radio" name="edit-time" data-edit="own" value="yes" ${d.own ? 'checked' : ''}> At a time of its own, for this room only</label>
          ${d.own ? `<div class="indent"><input type="time" data-edit="at" value="${esc(d.at)}" aria-label="This room's time"></div>` : ''}
        </fieldset>
        <div class="row">
          <button class="btn ghost" data-do="room-edit-lights" data-to="on" ${off}>All lights on</button>
          <button class="btn ghost" data-do="room-edit-lights" data-to="off" ${off}>All lights off</button>
        </div>
        <div>${rows || '<p class="muted">This room has nothing that can be set.</p>'}</div>`
    }
    return `
      <h2>${esc(name)} in ${esc(this._roomName(d.room))}</h2>
      <p class="muted">${esc(this._date(d.date, true))}. For this date only.</p>
      <label class="check"><input type="checkbox" data-edit="suspend" ${d.suspend ? 'checked' : ''}> Suspend: leave this room out of ${esc(name)} this time</label>
      ${body}
      <div class="row">
        <button class="btn" data-do="room-edit-save" ${off}>Save</button>
        ${d.had ? `<button class="btn danger" data-do="room-edit-undo" ${off}>Back to as scheduled</button>` : ''}
        <button class="btn ghost" data-do="popup-close">Cancel</button>
      </div>`
  }

  /** The room change the window holds, or null where it changes nothing. */
  _roomEditChange() {
    const d = this._edit
    if (d.suspend) return { kind: 'room', automation: d.automation, room: d.room, suspend: true }
    const entities = {}
    for (const e of this._roomEntities(d.room)) {
      const x = d.ent[e.entity_id]
      if (!x || x.mode === 'as') continue
      if (x.mode === 'leave') entities[e.entity_id] = null
      else if (x.mode.startsWith('option:')) entities[e.entity_id] = { option: x.mode.slice(7) }
      else if (x.mode === 'on' && e.dimmable) entities[e.entity_id] = { state: 'on', brightness_pct: Number(x.bri) || 100 }
      else entities[e.entity_id] = { state: x.mode }
    }
    const change = { kind: 'room', automation: d.automation, room: d.room, entities }
    if (d.own && d.at && d.at !== d.usual) change.at = d.at
    return Object.keys(entities).length || change.at ? change : null
  }

  _popupHtml() {
    if (!this._popup) return ''
    const inner =
      this._popup.kind === 'early'
        ? this._earlyPopup()
        : this._popup.kind === 'conflict'
          ? this._conflictPopup()
        : this._popup.kind === 'room-edit'
          ? this._roomEditPopup()
          : this._popup.kind === 'time'
            ? this._timePopup()
            : this._popup.kind === 'climate'
              ? this._climatePopup()
              : this._awayPopup()
    return `<div class="overlay" data-overlay="1"><div class="popup" role="dialog" aria-modal="true">${inner}</div></div>`
  }

  /** The Friday of this week: today if it is Friday, otherwise the next one. */
  _friday() {
    const today = this._data.today
    return addDays(today, (5 - weekdayOf(today) + 7) % 7)
  }

  /** How an entity is now, in a word or two. */
  _stateNow(id) {
    const state = this._hass && this._hass.states && this._hass.states[id]
    if (!state) return ''
    if (state.state === 'on' && state.attributes && state.attributes.brightness) {
      return `On, ${Math.round((state.attributes.brightness / 255) * 100)}%`
    }
    return String(state.state).replace(/^./, (c) => c.toUpperCase())
  }

  /**
   * Every time in the coming week that an automation sets this entity, with
   * the ones the client has suspended.
   */
  _entityTimes(id) {
    const found = []
    for (const day of this._data.days || []) {
      for (const a of day.automations) {
        const base = { date: day.date, automation: a.id, name: a.name, time: a.time, past: a.past }
        for (const set of a.sets || []) {
          if (set.entity === id) found.push({ ...base, room: set.room, text: set.text, fixed: set.fixed })
        }
        // A suspended entity is no longer in what the automation sets.
        for (const c of this._data.changes || []) {
          const mine =
            c.kind === 'room' &&
            c.automation === a.id &&
            c.from <= day.date &&
            day.date <= c.until &&
            (c.days === 'all' || c.days.includes(day.day)) &&
            c.entities &&
            c.entities[id] === null
          if (mine && !found.some((row) => row.date === day.date && row.automation === a.id && !row.suspended)) {
            // Only a change made here, for this one entity and date, is undone here.
            const own = Object.keys(c.entities).length === 1 && c.from === c.until
            found.push({ ...base, room: c.room, suspended: true, change: own ? c.id : null })
          }
        }
      }
    }
    return found
  }

  _rooms() {
    const rooms = this._data.rooms || []
    const room = rooms.find((r) => r.id === this._at.room)
    if (!room) return this._house(rooms)
    const entity = room.entities.find((e) => e.entity_id === this._at.entity)
    return entity ? this._entityPage(room, entity) : this._roomPage(room)
  }

  /** The house: its floors, and the rooms on each. */
  _house(rooms) {
    if (rooms.length === 0) return '<section class="card"><p class="muted">This house has no rooms.</p></section>'
    const floors = []
    for (const room of rooms) {
      const name = room.floor || 'Other rooms'
      let floor = floors.find((f) => f.name === name)
      if (!floor) floors.push((floor = { name, rooms: [] }))
      floor.rooms.push(room)
    }
    const off = this._data.rooms_off || []
    return floors
      .map(
        (floor) => `
        <section class="card">
          <h2>${esc(floor.name)}</h2>
          <div class="tiles">
            ${floor.rooms
              .map((room) => {
                const count = room.entities.filter((e) => !e.entity_id.startsWith('scene.') && !e.hidden && !e.reports).length
                return `
                  <button class="tile${off.includes(room.id) ? ' off' : ''}" data-do="open-room" data-id="${esc(room.id)}"${off.includes(room.id) ? ` aria-label="${esc(room.name)}, scheduling off"` : ''}>
                    <span class="tile-icon"><ha-icon icon="${esc(roomIcon(room))}"></ha-icon></span>
                    <span><strong>${esc(room.name)}</strong></span>
                    <span class="muted">${count} ${count === 1 ? 'device' : 'devices'}</span>
                  </button>`
              })
              .join('')}
          </div>
        </section>`,
      )
      .join('')
  }

  /** Day party mode: a day meal of the coming week, and the time its After day seuda runs in the party rooms. */
  _partyCard() {
    const rooms = this._data.day_party_rooms || []
    if (rooms.length === 0) {
      return `
      <section class="card">
        <h2>Day party</h2>
        <p class="muted">No day party rooms have been set, so it cannot be used yet.</p>
      </section>`
    }
    const names = rooms.map((id) => esc(this._roomName(id))).join(', ')
    const on = {}
    for (const change of this._data.changes || []) {
      if (change.kind === 'day_party') on[change.from] = String(change.at || '').slice(0, 5)
    }
    const rows = (this._data.meals || [])
      .filter((m) => m.meal === 'day')
      .map((m) => {
        const at = this._party[m.date] || on[m.date] || this._data.day_party_time || ''
        return `
          <div class="item">
            <div><strong>${esc(`${m.name}, ${this._date(m.date, true)}`)}</strong>${on[m.date] ? `<div class="state on">Day party until ${esc(this._t(on[m.date]))}</div>` : ''}</div>
            <div class="row bottom">
              <label class="field">Until<input type="time" data-party="${esc(m.date)}" value="${esc(at)}" aria-label="The time the day party ends"></label>
              <button class="btn" data-do="day-party" data-id="${esc(m.date)}" ${at && at !== on[m.date] && !this._busy ? '' : 'disabled'}>${on[m.date] ? 'Change the time' : 'Turn on'}</button>
            </div>
          </div>`
      })
      .join('')
    return `
      <section class="card">
        <h2>Day party</h2>
        <p class="muted">For a day meal that will run late. In the day party rooms, <strong>${names}</strong>, what the schedule does after the day seuda will wait until the time you enter. The rest of the house will run as usual.</p>
        ${rows || '<p class="muted">No Shabbos or Yom Tov day meals in the coming week.</p>'}
        <p class="muted">The time must be later than the scheduled time for "After day seuda". A room that something else in the schedule sets before that time will be left as that left it.</p>
      </section>`
  }

  /** The simcha time being entered: what the client typed, or the time the schedule suggests. */
  _simchaAt() {
    return this._quick.simchaAt || this._data.simcha_time || ''
  }

  /** The night parties that are on, each with its time, which can be changed. */
  _nightParties() {
    return (this._data.changes || [])
      .filter((change) => change.kind === 'simcha')
      .map((change) => {
        const now = String(change.at || this._data.simcha_time || '').slice(0, 5)
        const at = this._night[change.id] || now
        const dates =
          change.from === change.until
            ? this._date(change.from, true)
            : `${this._date(change.from, true)} to ${this._date(change.until, true)}`
        return `
          <div class="item">
            <div><strong>${esc(dates)}</strong><div class="state on">Night party until ${esc(this._t(now))}</div></div>
            <div class="row bottom">
              <label class="field">Until<input type="time" data-night="${esc(change.id)}" value="${esc(at)}" aria-label="The time the night party ends"></label>
              <button class="btn" data-do="night-party-time" data-id="${esc(change.id)}" ${at && at !== now && !this._busy ? '' : 'disabled'}>Change the time</button>
            </div>
          </div>`
      })
      .join('')
  }

  /** Whether night party mode would do anything: the house has night party rooms. */
  _simchaCan() {
    return (this._data.simcha_rooms || []).length > 0
  }

  _simchaWords() {
    const rooms = this._data.simcha_rooms || []
    if (rooms.length === 0) {
      return '<p class="muted">No night party rooms have been set, so it cannot be used yet.</p>'
    }
    const names = rooms.map((id) => esc(this._roomName(id))).join(', ')
    return `<p class="muted">For a night that will run late. On the dates you choose, Night will run at the time you enter in the night party rooms: <strong>${names}</strong>. The rest of the house will have its Night as usual.</p>`
  }

  /** A room's own Night as it is being filled in, starting from what the house has. */
  _childDraft(roomId) {
    if (!this._child[roomId]) {
      const saved = (this._data.room_night || {})[roomId]
      const minutes = saved && saved.minutes ? saved.minutes : 60
      this._child[roomId] = {
        // '' (with the house), 'earlier', 'later' or 'clock'
        choice: !saved ? '' : saved.at ? 'clock' : saved.mode === 'adult' ? 'later' : 'earlier',
        hours: Math.floor(minutes / 60),
        minutes: minutes % 60,
        at: saved && saved.at ? saved.at.slice(0, 5) : '',
      }
    }
    return this._child[roomId]
  }

  /**
   * Whether what is filled in is kept by the house as its earlier kind
   * ("child") or its later kind ("adult"). A clock time is later when it
   * falls after the house's Night and before the house's day starts over.
   */
  _nightKind(roomId, d) {
    if (d.choice === 'earlier') return 'child'
    if (d.choice === 'later') return 'adult'
    const { night } = this._nightTonight(roomId)
    if (!night || !d.at) return 'child'
    const mins = (clock) => {
      const [h, m] = clock.split(':').map(Number)
      return h * 60 + m
    }
    const rollover = String(this._data.rollover || '04:00').slice(0, 5)
    const after = (((mins(d.at) - mins(night)) % 1440) + 1440) % 1440
    const left = (((mins(rollover) - mins(night)) % 1440) + 1440) % 1440
    return after > 0 && after < left ? 'adult' : 'child'
  }

  /**
   * Tonight's usual Night of the house, as HH:MM, where the house has one,
   * and the time the schedule gives the room tonight, where it gives one.
   */
  _nightTonight(roomId) {
    const days = this._data.days || []
    const day = days.find((d) => d.date === this._data.today && d.night_usual) || days.find((d) => d.night_usual)
    const own = day && day.night_rooms ? day.night_rooms[roomId] : ''
    return { night: day ? day.night_usual.slice(11, 16) : '', own: own ? own.slice(11, 16) : '' }
  }

  _childCard(room) {
    const d = this._childDraft(room.id)
    const saved = (this._data.room_night || {})[room.id]
    const kind = this._nightKind(room.id, d)
    const adult = kind === 'adult'
    const word = d.choice === 'later' ? 'later' : 'earlier'
    // Hours and minutes are counted from the room's own time, where the schedule gives it one.
    const { night, own } = this._nightTonight(room.id)
    const from = own || night
    const tonight = own
      ? `Tonight this room's Night is set for ${this._t(own)} (the scheduled "Night" is at ${this._t(night)})`
      : `Tonight the scheduled "Night" is at ${this._t(night)}`
    const whose = own ? "this room's usual Night" : 'the scheduled "Night"'
    const rollover = String(this._data.rollover || '04:00').slice(0, 5)
    const apart = Number(d.hours) * 60 + Number(d.minutes)
    const mins = (clock) => {
      const [h, m] = clock.split(':').map(Number)
      return h * 60 + m
    }
    const byAmount = d.choice === 'earlier' || d.choice === 'later'
    let computed = ''
    if (night && byAmount && apart > 0) {
      const at = (((mins(from) + (adult ? apart : -apart)) % 1440) + 1440) % 1440
      const clock = `${String(Math.floor(at / 60)).padStart(2, '0')}:${String(at % 60).padStart(2, '0')}`
      // How long after Night the house's day starts over; a later Night has to be before that.
      const room_left = (((mins(rollover) - mins(from)) % 1440) + 1440) % 1440
      computed =
        adult && apart >= room_left
          ? `${tonight}, and this would be at ${this._t(clock)}, which is not before the schedule resets at ${this._t(rollover)}. On such a night the room will keep its usual time.`
          : `${tonight}, so with this it will be at <strong>${this._t(clock)}</strong>.`
    } else if (night) {
      computed = `${tonight}.`
    }
    const valid = byAmount ? apart >= 1 && apart <= 720 : d.choice === 'clock' ? Boolean(d.at) : false
    const same =
      saved &&
      (d.choice === 'clock'
        ? Boolean(saved.at) && saved.at.slice(0, 5) === d.at
        : byAmount && !saved.at && (saved.mode || 'child') === kind && saved.minutes === apart)
    const off = this._busy ? 'disabled' : ''
    const option = (value, label) => `<option value="${value}" ${d.choice === value ? 'selected' : ''}>${label}</option>`
    let detail = ''
    if (byAmount) {
      detail = `
          <div class="row">
            <input type="number" min="0" max="12" data-child="hours" data-id="${esc(room.id)}" value="${esc(d.hours)}" aria-label="Hours ${word}"> hours
            <input type="number" min="0" max="59" data-child="minutes" data-id="${esc(room.id)}" value="${esc(d.minutes)}" aria-label="Minutes ${word}"> minutes ${word} than ${whose}
          </div>
          <p class="muted">${computed} It moves with ${whose}, so it can differ on Shabbos and Yom Tov.</p>`
    } else if (d.choice === 'clock') {
      detail = `
          <input type="time" data-child="at" data-id="${esc(room.id)}" value="${esc(d.at)}" aria-label="Clock time of this room's Night">
          <p class="muted">${night ? `${tonight}. ` : ''}Setting a clock time will not change from night to night. It will be the same on Shabbos and Yom Tov, whatever time the scheduled "Night" is then.${
            d.at && adult
              ? ` The time you entered is later than the scheduled "Night" tonight. It must be before the schedule resets at ${this._t(rollover)}; on a night when it is earlier than the scheduled "Night", the room will run at the scheduled "Night".`
              : ''
          }</p>
          ${d.at && !adult ? `<p class="muted">The time you entered is earlier than the scheduled "Night" for tonight; on a night when it is later, the room will run at the scheduled "Night".</p>` : ''}`
    }
    const effect = !d.choice
      ? ''
      : adult
        ? 'The "Night" schedule will leave this room as it is, and the room\'s Night will run at its own, later time.'
        : 'From this room\'s own Night until the scheduled "Night", automations will skip this room, so it will stay as its Night left it.'
    return `
      <section class="card">
        <h2>Adjust <u>${esc(room.name)}</u> night-time</h2>
        <p class="muted">When this room's "Night" automation will run: as scheduled, earlier, or later.</p>
        <label class="field">${esc(room.name)} should enter night mode at
          <select data-child="choice" data-id="${esc(room.id)}" ${off}>
            ${d.choice ? '' : '<option value="" selected disabled>Choose…</option>'}
            ${option('earlier', 'Earlier than scheduled')}
            ${option('later', 'Later than scheduled')}
            ${option('clock', 'At a clock time')}
          </select>
        </label>
        ${
          d.choice
            ? `<div class="indent">${detail}</div>
        <div class="row">
          <button class="btn" data-do="child-save" data-id="${esc(room.id)}" ${valid && !same && !this._busy ? '' : 'disabled'}>${saved ? 'Save the change' : 'Turn on'}</button>
          <button class="btn ghost" data-do="child-cancel" data-id="${esc(room.id)}" ${this._busy ? 'disabled' : ''}>Cancel</button>
        </div>`
            : ''
        }
        ${effect ? `<p class="muted">${effect}</p>` : ''}
        <p><strong>This change has no end date.</strong> It will apply every night, Shabbos and Yom Tov included, until you change it here or cancel it.</p>
      </section>`
  }

  /** One room: its scheduling switch, and everything in it. */
  _roomPage(room) {
    const off = (this._data.rooms_off || []).includes(room.id)
    const until = this._until[room.id] || ''
    const first = this._untilFrom[room.id] || ''
    const later = first && first > this._data.today
    const timed = (this._data.changes || []).filter((c) => c.kind === 'room_switch' && c.room === room.id)
    const entities = room.entities.filter((e) => !e.entity_id.startsWith('scene.') && !e.hidden && !e.reports)
    const lines = entities
      .map((e) => {
        const times = this._entityTimes(e.entity_id).filter((t) => !t.past)
        const next = times.find((t) => !t.suspended)
        const suspended = times.filter((t) => t.suspended).length
        const now = this._stateNow(e.entity_id)
        return `
          <button class="line" data-do="open-entity" data-id="${esc(e.entity_id)}">
            <span>
              <strong>${esc(e.name)}</strong>
              <span class="muted"><br>${next ? `Next: ${esc(this._date(next.date))} ${esc(this._t(next.time.slice(11, 16)))}, ${esc(next.text)}` : 'Nothing set in the coming week'}${suspended ? ` · ${suspended} suspended` : ''}</span>
            </span>
            <span class="tag">${esc(now)}</span>
          </button>`
      })
      .join('')
    const climate = this._roomClimate(room)
    const sections = [
      ['sec-scheduling', 'Schedules On/Off'],
      ['sec-night', `Adjust ${room.name} night-time`],
      ...(climate ? [['sec-climate', 'Climate']] : []),
      ['sec-schedule', "This room's schedule"],
      ['sec-entities', "This room's entities"],
    ]
    return `
      <button class="back" data-do="open-room" data-id="">‹ All rooms</button>
      <h1 class="page-title">${esc(room.name)}</h1>
      <div class="room-page">
      <nav class="room-nav" aria-label="Sections of this room">
        ${sections.map(([id, name]) => `<button type="button" data-do="jump" data-id="${id}">${esc(name)}</button>`).join('')}
      </nav>
      <div class="room-sections">
      <section class="card" id="sec-scheduling">
        <div class="row between">
          <h2>Schedules On/Off</h2>
          <span class="state ${off ? 'off' : 'on'}">Scheduling ${off ? 'off' : 'on'}</span>
        </div>
        <p class="muted">While a room's scheduling is off, automations will skip this room. Turn it off or on with no end, or pick dates: it can start on a later date, and it will go back by itself the day after the last one.</p>
        ${timed.map((c) => `<div class="muted">${esc(c.scheduling === 'off' ? 'Off' : 'On')} ${esc(this._describe(c).when)} <button class="room-link" data-do="remove" data-id="${esc(c.id)}">Remove</button></div>`).join('')}
        <div class="row">
          <button class="btn" data-do="switch" data-id="${esc(room.id)}" data-to="${off ? 'on' : 'off'}" ${this._busy ? 'disabled' : ''}>Turn scheduling ${off ? 'on' : 'off'}</button>
        </div>
        <p class="or">Or</p>
        <div class="until-part">
          ${this._calendar(`room-until-${room.id}`, {
            range: true,
            from: first,
            until,
            from_field: ['untilFrom', room.id],
            until_field: ['until', room.id],
            label: off ? 'On' : 'Off',
            hint: 'Tap the first date, then the last. Tap today first to start now; a later first date will start at the beginning of that day.',
          })}
          <div>
            <button class="btn" data-do="until" data-id="${esc(room.id)}" data-to="${off ? 'on' : 'off'}" ${until && !this._busy ? '' : 'disabled'}>${off ? 'On' : 'Off'} ${later ? `from ${esc(this._numeric(first))} ` : ''}until ${esc(until ? this._numeric(until) : '--/--/----')}</button>
          </div>
        </div>
      </section>
      <div id="sec-night">${this._childCard(room)}</div>
      ${climate}
      <section class="card" id="sec-schedule">
        <h2>This room's schedule</h2>
        <p class="muted">What the automations do in this room in the coming days. Edit a line to change it for that date only.</p>
        <label class="days-ahead">Show
          <select data-room-days>
            ${[[3, 'the next 3 days'], [7, 'the next week'], [14, 'the next two weeks']].map(([n, words]) => `<option value="${n}" ${this._roomDays() === n ? 'selected' : ''}>${words}</option>`).join('')}
          </select>
        </label>
        <div class="day-parts">${this._dayCards(room.id, false, true).trim() || '<p class="muted">Nothing is set in this room in those days.</p>'}</div>
      </section>
      <section class="card" id="sec-entities">
        <h2>This room's entities</h2>
        <p class="muted">Tap one to see when it is changed in the coming week.</p>
        <div class="list">${lines || '<p class="muted">This room has nothing that is scheduled.</p>'}</div>
      </section>
      </div>
      </div>`
  }

  /** One entity: each time it is changed in the coming week, to suspend or bring back. */
  _entityPage(room, entity) {
    const id = entity.entity_id
    const times = this._entityTimes(id)
    const off = (this._data.rooms_off || []).includes(room.id)
    let rows = ''
    let day = ''
    for (const t of times) {
      if (t.date !== day) {
        day = t.date
        rows += `<h3>${esc(this._date(t.date, true))}</h3>`
      }
      let action = ''
      if (t.past) action = '<span class="muted">Done</span>'
      else if (t.suspended) {
        action = t.change
          ? `<button class="btn ghost" data-do="remove" data-id="${esc(t.change)}" ${this._busy ? 'disabled' : ''}>Bring back</button>`
          : '<span class="muted">Suspended</span>'
      } else if (t.fixed) action = '<span class="muted">Part of a scene</span>'
      else {
        action = `<button class="btn" data-do="suspend" data-id="${esc(id)}" data-date="${esc(t.date)}" data-automation="${esc(t.automation)}" data-room="${esc(t.room)}" ${this._busy ? 'disabled' : ''}>Suspend</button>`
      }
      rows += `
        <div class="item${t.past ? ' auto past' : ''}" style="display:flex">
          <div>
            <div><span class="time">${esc(this._t(t.time.slice(11, 16)))}</span> <strong>${esc(t.name)}</strong></div>
            <div class="${t.suspended ? 'state off' : 'muted'}">${t.suspended ? 'Suspended: left as it is' : `Set to ${esc(t.text)}`}</div>
          </div>
          ${action}
        </div>`
    }
    return `
      <button class="back" data-do="open-entity" data-id="">‹ ${esc(room.name)}</button>
      <section class="card">
        <div class="row between">
          <h2>${esc(entity.name)}</h2>
          <span class="tag">${esc(this._stateNow(id))}</span>
        </div>
        <p class="muted">These are the times the schedule changes it in the coming week. Suspend one and it will be left as it is at that time, that once.</p>
        ${off ? `<p class="state off">Scheduling is off for ${esc(room.name)}, so nothing here runs.</p>` : ''}
      </section>
      <section class="card">
        <h2>Coming week</h2>
        ${rows || '<p class="muted">Nothing changes it in the coming week.</p>'}
      </section>`
  }

  // --- what the client does ------------------------------------------------

  _click(event) {
    // A tap outside a pop-up closes it.
    if (event.target.dataset && event.target.dataset.overlay) {
      if (!this._pressedOutside) return
      this._popup = null
      return this._render()
    }
    // A tap outside a calendar, on nothing that does anything, cancels what was chosen on it.
    if (!event.target.closest('.month, [data-do], input, select, textarea, label, button, a')) return this._calCancel()
    const target = event.target.closest('[data-do]')
    if (!target || target.disabled) return
    const id = target.dataset.id
    const today = this._data && this._data.today
    switch (target.dataset.do) {
      case 'tab':
        // Tapping Rooms again goes back to the whole house.
        if (id === 'rooms') this._at = { room: '', entity: '' }
        this._tab = id
        this._message = null
        return this._render()
      case 'child-cancel': {
        // Back to the scheduled Night: what is saved is taken away, and what is chosen is cleared.
        const room = id
        if (!(this._data.room_night || {})[room]) {
          delete this._child[room]
          return this._render()
        }
        return this._do(async () => {
          await this._service('set_room_night', { room })
          delete this._child[room]
        }, 'This room will go back to the scheduled "Night".')
      }
      case 'child-save': {
        const d = this._childDraft(id)
        const byAmount = d.choice === 'earlier' || d.choice === 'later'
        const how = byAmount ? { minutes: Number(d.hours) * 60 + Number(d.minutes) } : { at: d.at }
        const mode = this._nightKind(id, d)
        const parties = (this._data.simcha_rooms || []).includes(id)
          ? (this._data.changes || []).filter((c) => c.kind === 'simcha' && c.until >= today)
          : []
        return this._guard(
          parties.map((c) => `A night party is on: ${this._inPlace(c)}. On those nights ${this._roomName(id)} will go by the party's time, not by this one.`),
          () => this._do(async () => {
            await this._service('set_room_night', { room: id, mode, ...how })
            delete this._child[id]
          }, `${this._roomName(id)} night-time is adjusted. It will stay this way until you change it.`),
        )
      }
      case 'open-room':
        this._at = { room: id, entity: '' }
        this._message = null
        return this._render()
      case 'open-entity':
        this._at = { ...this._at, entity: id }
        this._message = null
        return this._render()
      case 'suspend': {
        const { automation, room, date } = target.dataset
        const others = this._overlapping('room', date, date, (c) => c.automation === automation && c.room === room)
        return this._guard(
          others.map((c) => `This room already has a change then: ${this._inPlace(c)}. Where the two differ, the new one will win.`),
          () => this._do(
            () => this._add({ kind: 'room', automation, room, entities: { [id]: null } }, date, date),
            'Suspended for that time.',
          ),
        )
      }
      case 'room':
        this._room = this._room === id ? '' : id
        return this._render()
      case 'remove':
        return this._do(() => this._service('remove_change', { id }), 'Removed.')
      case 'sunday-on':
        return this._do(async () => {
          await this._add({ kind: 'day_as', day: 'sunday' }, id, id)
          this._dayDetail = {}
          this._yearAt = 0
        }, 'Saved for that date.')
      case 'hagadol-on': {
        const h = this._data.before_hagadol
        if (!h) return undefined
        return this._do(async () => {
          await this._add({ kind: 'day_as', day: 'shabbos_hagadol' }, h.from, h.shabbos)
          this._dayDetail = {}
          this._yearAt = 0
        }, 'This Shabbos will run like Shabbos Hagadol.')
      }
      case 'hagadol-off':
        return this._do(async () => {
          await this._service('remove_change', { id })
          this._dayDetail = {}
          this._yearAt = 0
        }, 'This Shabbos is back to a regular Shabbos.')
      case 'sunday-off':
        return this._do(async () => {
          await this._service('remove_change', { id })
          this._dayDetail = {}
          this._yearAt = 0
        }, 'That date is back on its usual schedule.')
      case 'home-open':
        this._away = { run: '@home', rooms: [], end: 'date', from: '', date: '' }
        this._popup = { kind: 'away' }
        return this._render()
      case 'clear':
        this._form = this._emptyForm()
        return this._render()
      case 'save':
        return this._save()
      case 'popup-close':
        this._popup = null
        return this._render()
      case 'early-open':
        this._popup = { kind: 'early', at: undefined }
        return this._render()
      case 'early-confirm': {
        const at = this._popup && this._popup.at !== undefined ? this._popup.at : this._week().start
        const w = this._week()
        return this._do(async () => {
          // One change for the week: a new one takes the place of the old.
          for (const change of w.mine) await this._service('remove_change', { id: change.id })
          await this._add({ kind: 'shabbos', week: 'early', start: { kind: 'clock', at } }, w.friday, w.friday)
          this._popup = null
        }, `Early Shabbos is set for this week, at ${this._t(at)}.`)
      }
      case 'late': {
        const w = this._week()
        return this._do(async () => {
          for (const change of w.mine) await this._service('remove_change', { id: change.id })
          // Where the house's own settings make the week early, late needs a change of its own.
          if (w.sh && w.sh.early) await this._add({ kind: 'shabbos', week: 'late' }, w.friday, w.friday)
        }, 'Late Shabbos is set for this week.')
      }
      case 'room-edit-open':
        this._openRoomEdit(id, target.dataset.automation, target.dataset.room)
        return this._render()
      case 'room-edit-lights':
        for (const e of this._roomEntities(this._edit.room)) {
          if (e.entity_id.startsWith('light.')) {
            this._edit.ent[e.entity_id] = { mode: target.dataset.to, bri: 100 }
          }
        }
        return this._render()
      case 'room-edit-save':
      case 'room-edit-undo': {
        const d = this._edit
        const was = (this._data.changes || []).filter(
          (c) => c.kind === 'room' && c.automation === d.automation && c.room === d.room && c.from === d.date && c.until === d.date,
        )
        const change = target.dataset.do === 'room-edit-save' ? this._roomEditChange() : null
        return this._do(async () => {
          // One change for the line: a new one takes the place of the old.
          for (const c of was) await this._service('remove_change', { id: c.id })
          if (change) await this._add(change, d.date, d.date)
          this._popup = null
        }, change ? 'Saved for that date.' : 'Back to as scheduled.')
      }
      case 'away-floor': {
        const open = new Set(this._away.open || [])
        if (open.has(id)) open.delete(id)
        else open.add(id)
        this._away.open = [...open]
        return this._render()
      }
      case 'jump': {
        const section = this.shadowRoot.getElementById(id)
        if (section) section.scrollIntoView({ behavior: 'smooth', block: 'start' })
        return undefined
      }
      case 'time-open':
        this._openTimeEdit(id, target.dataset.automation)
        return this._render()
      case 'time-save': {
        // Nothing is stored yet: this checks what was entered, then asks to confirm.
        const e = this._edit
        const sum = this._timeSummary()
        if (!e.end) {
          e.error = `Choose an end date first. A change has to have an end: it will run from ${this._date(e.date, true)} up to, not including, the end date. To change one day only, choose the next day, ${this._date(addDays(e.date, 1), true)}.`
        } else if (e.mode === 'clock' ? !e.clock : !(this._shiftMinutes() >= 1 && this._shiftMinutes() <= 720)) {
          e.error = e.mode === 'clock' ? 'Enter the new time.' : 'Enter how many hours and minutes earlier or later, up to 12 hours.'
        } else if (sum.count === 0) {
          e.error = `${e.name} does not run on ${e.day_name || 'this kind of day'} between those dates, so there is nothing to change.`
        } else {
          e.error = ''
          e.step = 'confirm'
        }
        return this._render()
      }
      case 'time-back':
        this._edit.step = 'edit'
        return this._render()
      case 'time-confirm': {
        const e = this._edit
        if (!e.until || e.step !== 'confirm') return undefined
        let change
        if (e.mode === 'clock') {
          // A time before the rollover belongs to the end of that night.
          const late = e.clock < this._data.rollover
          change = { kind: 'time', automation: e.automation, time: { kind: 'clock', at: e.clock, ...(late ? { day_offset: 1 } : {}) } }
        } else {
          change = { kind: 'time', automation: e.automation, shift_minutes: this._shiftMinutes() * (e.direction === 'earlier' ? -1 : 1) }
        }
        const sum = this._timeSummary()
        const others = this._overlapping('time', e.date, e.until, (c) => c.automation === e.automation)
        return this._guard(
          others.map((c) => `Its time is already changed: ${this._inPlace(c)}. On the dates both cover, the new time will take its place.`),
          () => this._do(async () => {
            await this._add(change, e.date, e.until, e.day ? [e.day] : 'all')
            this._popup = null
          }, `${e.name} is changed ${sum.count} ${sum.count === 1 ? 'time' : 'times'}: now ${sum.now}.`),
        )
      }
      case 'up-day':
        this._upDate = id
        this._upMonth = id.slice(0, 7)
        this._render()
        {
          const card = this.shadowRoot.querySelector('.ygrid')
          const below = card && card.closest('section') && card.closest('section').nextElementSibling
          if (below) below.scrollIntoView({ behavior: 'smooth', block: 'start' })
        }
        return undefined
      case 'up-month':
        this._upMonth = id
        return this._render()
      case 'up-all':
        this._upAll = !this._upAll
        return this._render()
      case 'up-open':
        this._upOpen[id] = !this._upOpen[id]
        this._render()
        // An automation that is opened is brought to the top, its name in view.
        if (this._upOpen[id] && id.split('|').length === 2) {
          const head = [...this.shadowRoot.querySelectorAll('.up-head')].find((b) => b.dataset.id === id)
          if (head) head.parentElement.scrollIntoView({ behavior: 'smooth', block: 'start' })
        }
        return undefined
      case 'day-toggle': {
        const open = id in this._dayOpen ? this._dayOpen[id] : id === this._data.today
        this._dayOpen[id] = !open
        return this._render()
      }
      case 'conflict-yes': {
        const p = this._popup
        if (!p || p.kind !== 'conflict') return undefined
        this._popup = p.back || null
        return p.proceed()
      }
      case 'conflict-no': {
        const p = this._popup
        this._popup = (p && p.back) || null
        return this._render()
      }
      case 'cal-day':
        return this._calPick(target.dataset.cal, id)
      case 'cal-month':
        this._cal[target.dataset.cal] = { ...(this._cal[target.dataset.cal] || {}), month: id }
        return this._render()
      case 'away-open':
        this._away = { run: 'off', rooms: [], end: target.dataset.to, from: '', date: '', from_time: '', until_time: '' }
        this._popup = { kind: 'away' }
        return this._render()
      case 'night-tap': {
        const at = String(this._data.simcha_time || '').slice(0, 5)
        return this._guard(this._nightPartyConflicts(id, id), () =>
          this._do(() => this._add({ kind: 'simcha', at }, id, id), `Night party is on, until ${this._t(at)}.`))
      }
      case 'simcha': {
        const from = this._quick.simchaFrom
        const until = this._quick.simchaUntil && this._quick.simchaUntil >= from ? this._quick.simchaUntil : from
        return this._guard(this._nightPartyConflicts(from, until), () =>
          this._do(() => this._add({ kind: 'simcha', at: this._simchaAt() }, from, until), 'Night party is on for those dates.'))
      }
      case 'start-away': {
        const a = this._away
        const data = { run: a.run, until: a.end === 'motzei' || a.end === 'none' ? a.end : a.date }
        if (a.end === 'date' && a.from && a.from > this._data.today) data.from = a.from
        if (a.end === 'date' && a.run !== '@home') {
          // A start and an end time (Nosson, 13 December 2026). A start time is on the first date tapped.
          if (a.from_time) {
            data.from = a.from || a.date
            data.from_time = a.from_time
          }
          if (a.until_time) data.until_time = a.until_time
        }
        if (a.run === 'rooms') data.rooms = a.rooms || []
        if (a.run === '@home') {
          return this._do(async () => {
            await this._service('start_away', data)
            this._popup = null
          }, 'Saved. The default schedule will run on those dates.')
        }
        const lines = []
        const now = this._data.away
        const planned = this._data.away_planned
        if (now && now.by === 'client') lines.push(`Away mode is on now, ${now.no_end ? 'with no end date' : `until ${this._moment(now.ends_at)}`}. The new choice will take over from the moment it starts.`)
        else if (now) lines.push(`Vacation mode (${now.name}) is on${now.ends_at ? ` until ${this._moment(now.ends_at)}` : ''}. The new choice will take over from it while it lasts.`)
        if (planned) lines.push(`A vacation is planned: ${planned.name}, from ${this._moment(planned.starts_at)} ${planned.no_end ? 'with no end date' : `until ${this._moment(planned.ends_at)}`}. Where the two share dates, the new choice will win.`)
        return this._guard(lines, () => this._do(async () => {
          await this._service('start_away', data)
          this._popup = null
        }, 'Away mode is on.'))
      }
      case 'end-away':
        return this._do(() => this._service('end_away', {}), 'Vacation mode has ended.')
      case 'night-party-time': {
        const was = (this._data.changes || []).find((change) => change.id === id)
        const at = this._night[id]
        if (!was || !at) return undefined
        return this._do(async () => {
          // The same dates with the new time take the place of the old one.
          await this._service('remove_change', { id })
          await this._add({ kind: 'simcha', at }, was.from, was.until)
          delete this._night[id]
        }, 'The night party has its new time.')
      }
      case 'day-party': {
        const at = this._party[id] || this._data.day_party_time
        return this._do(async () => {
          // One day party for a date: a new time takes the place of the old one.
          for (const change of this._data.changes || []) {
            if (change.kind === 'day_party' && change.from === id) {
              await this._service('remove_change', { id: change.id })
            }
          }
          await this._add({ kind: 'day_party', at }, id, id)
          delete this._party[id]
        }, 'Day party is on for that meal.')
      }
      case 'meal-out':
        return this._do(() => this._add({ kind: 'meal_out', meal: target.dataset.to }, id, id), 'Saved for that meal.')
      case 'switch':
        return this._do(() => this._service('set_room_scheduling', { room: id, scheduling: target.dataset.to }))
      case 'climate-open':
        this._popup = { kind: 'climate', entity: id, hours: '' }
        return this._render()
      case 'climate-suspend': {
        const p = this._popup
        if (!p || p.kind !== 'climate') return undefined
        const data = { entity_id: p.entity }
        if (p.hours) data.hours = Number(p.hours)
        return this._do(async () => {
          await this._service('suspend_climate', data)
          this._popup = null
        }, 'Suspended. Climate will leave it alone.')
      }
      case 'climate-resume':
        return this._do(
          () => this._service('resume_climate', { entity_id: id }),
          'Resumed. Climate sets it again now.',
        )
      case 'climate-button': {
        const data = { button: Number(target.dataset.to) }
        if (target.dataset.room) data.room = target.dataset.room
        else if (target.dataset.device) data.device = target.dataset.device
        this._loadLater()
        return this._do(() => this._service('set_climate', data))
      }
      case 'climate-wake':
        this._loadLater()
        return this._do(
          () => this._service('set_climate', { wake_up: target.dataset.to === 'on' }),
          target.dataset.to === 'on' ? 'Warmer mornings are on.' : 'Warmer mornings are off.',
        )
      case 'auto-close':
        return this._do(() => this._service('set_auto_close', { auto_close: target.dataset.to }))
      case 'until': {
        const until = this._until[id]
        const from = this._untilFrom[id] && this._untilFrom[id] > today ? this._untilFrom[id] : today
        const others = this._overlapping('room_switch', from, until, (c) => c.room === id)
        return this._guard(
          others.map((c) => `Already in place: ${this._inPlace(c)}. On the dates both cover, the new one will take its place.`),
          () => this._do(async () => {
            await this._add({ kind: 'room_switch', room: id, scheduling: target.dataset.to }, from, until)
            delete this._until[id]
            delete this._untilFrom[id]
          }, from > today ? 'Saved. It will start on that date and go back by itself afterwards.' : 'Saved. It will go back by itself afterwards.'),
        )
      }
      default:
    }
  }

  /**
   * Before a change that overrides one in place, or is overridden by one:
   * say which, and go on only when the client confirms. ``lines`` are the
   * conflicts in words; with none, it goes straight on.
   */
  _guard(lines, proceed) {
    if (!lines.length) return proceed()
    this._popup = { kind: 'conflict', lines, proceed, back: this._popup }
    this._message = null
    return this._render()
  }

  /** The changes in place of some kind that share dates with a span, and pass ``same``. */
  _overlapping(kind, from, until, same = () => true) {
    return (this._data.changes || []).filter(
      (c) => c.kind === kind && c.from <= until && from <= c.until && same(c),
    )
  }

  /** A change in place, in words, for a conflict's line. */
  _inPlace(c) {
    const d = this._describe(c)
    return `${d.what} (${d.when})`
  }

  /**
   * The nights of Succos among some dates, where the succa is a night party
   * room: the nights people sleep there. Which date is which day is as the
   * house sent it.
   */
  _succaNights(from, until) {
    const succa = this._data.succa_room
    if (!succa || !(this._data.simcha_rooms || []).includes(succa)) return []
    const days = [...(this._data.days || []), ...((this._year && this._year.days) || [])]
    const found = new Set()
    for (const d of days) {
      if (d.date < from || d.date > until) continue
      if (/^(erev_succos|succos|chol_hamoed_succos|hoshana_rabba)/.test(d.day || '')) found.add(d.date)
    }
    return [...found].sort()
  }

  /** What a night party on some dates overrides, or shares dates with. */
  _nightPartyConflicts(from, until, skip = '') {
    const nights = this._succaNights(from, until)
    const succa = nights.length
      ? [
          `${nights.length === 1 ? 'This is a night' : `${nights.length} of these are nights`} of Succos. The night party will also keep the ${this._roomName(this._data.succa_room)}, where people may be sleeping, as it is until the party's time.`,
        ]
      : []
    const lines = succa.concat(this._overlapping('simcha', from, until, (c) => c.id !== skip).map(
      (c) => `A night party is already on: ${this._inPlace(c)}. On the nights both cover, the new time will take its place.`,
    ))
    const own = this._data.room_night || {}
    for (const room of this._data.simcha_rooms || []) {
      if (own[room]) lines.push(`${this._roomName(room)} has a night-time of its own. On a night party night it will go by the party's time instead.`)
    }
    return lines
  }

  _conflictPopup() {
    const p = this._popup
    return `
      <h2>Before you confirm</h2>
      <ul class="conflicts">${p.lines.map((line) => `<li>${esc(line)}</li>`).join('')}</ul>
      <p class="muted">Nothing is changed until you confirm.</p>
      <div class="row">
        <button class="btn" data-do="conflict-yes" ${this._busy ? 'disabled' : ''}>Confirm</button>
        <button class="btn ghost" data-do="conflict-no">Cancel</button>
      </div>`
  }

  _add(change, from, until, days = 'all') {
    return this._service('add_change', { change: { from, until, days, ...change } })
  }

  async _change(event) {
    const el = event.target
    const f = this._form
    if (el.dataset.set === 'room') {
      this._room = el.value
      return this._render()
    }
    if (el.dataset.night) {
      this._night[el.dataset.night] = el.value
      return this._render()
    }
    if (el.dataset.party) {
      this._party[el.dataset.party] = el.value
      return this._render()
    }
    if (el.dataset.quick) {
      this._quick[el.dataset.quick] = el.value
      return this._render()
    }
    if (el.dataset.until) {
      this._until[el.dataset.until] = el.value
      return this._render()
    }
    if (el.dataset.untilFrom) {
      this._untilFrom[el.dataset.untilFrom] = el.value
      return this._render()
    }
    if (el.dataset.child) {
      const room = el.dataset.id
      const d = this._childDraft(room)
      const key = el.dataset.child
      if (key === 'choice') {
        d.choice = el.value
        // Back with the house takes it away at once, where the house has it.
        if (!el.value && (this._data.room_night || {})[room]) {
          return this._do(async () => {
            await this._service('set_room_night', { room })
            delete this._child[room]
          }, 'This room will go back to the scheduled "Night".')
        }
      } else if (key === 'hours') d.hours = Math.min(12, Math.max(0, Math.round(Number(el.value) || 0)))
      else if (key === 'minutes') d.minutes = Math.min(59, Math.max(0, Math.round(Number(el.value) || 0)))
      else d[key] = el.value
      return this._render()
    }
    if (el.dataset.away) {
      this._away[el.dataset.away] = el.value
      return this._render()
    }
    if (el.dataset.roomDays !== undefined) {
      // How many days a room's schedule shows, kept on this device.
      try {
        window.localStorage.setItem('ryton-room-days', el.value)
      } catch (error) {
        // A browser that keeps nothing still shows the choice until the page is left.
      }
      this._roomDaysChosen = Number(el.value)
      return this._render()
    }
    if (el.dataset.climatePreset) {
      const data = { [`${el.dataset.climatePreset}_preset`]: el.value }
      if (el.dataset.room) data.room = el.dataset.room
      else if (el.dataset.device) data.device = el.dataset.device
      this._loadLater()
      return this._do(() => this._service('set_climate', data), el.value ? 'Saved. It will stay until you change it back.' : 'Saved.')
    }
    if (el.dataset.clock) {
      try {
        window.localStorage.setItem('ryton-clock', el.dataset.clock)
      } catch (error) {
        // Without storage the choice lasts until the page is opened again.
      }
      return this._render()
    }
    if (el.dataset.mealDate) {
      // Away flips it to away for that meal; Home takes the change away again.
      const date = el.dataset.mealDate
      if (el.checked) {
        return this._do(() => this._add({ kind: 'meal_out', meal: el.dataset.meal }, date, date), 'Away for that meal.')
      }
      return this._do(() => this._service('remove_change', { id: el.dataset.out }), 'Home for that meal.')
    }
    if (el.dataset.editEnt && this._edit) {
      const x = this._edit.ent[el.dataset.editEnt] || { bri: 100 }
      this._edit.ent[el.dataset.editEnt] = { ...x, mode: el.value }
      return this._render()
    }
    if (el.dataset.editBri && this._edit) {
      const x = this._edit.ent[el.dataset.editBri]
      x.bri = Math.min(100, Math.max(1, Math.round(Number(el.value) || 100)))
      return this._render()
    }
    if (el.dataset.edit && this._edit) {
      const key = el.dataset.edit
      if (key === 'minutes') this._edit.minutes = Math.min(59, Math.max(0, Math.round(Number(el.value) || 0)))
      else if (key === 'hours') this._edit.hours = Math.min(12, Math.max(0, Math.round(Number(el.value) || 0)))
      else if (key === 'end') {
        // The end date does not get the change: the last date changed is the day before.
        this._edit.end = el.value
        this._edit.until = el.value ? addDays(el.value, -1) : ''
        this._edit.error = ''
      } else if (key === 'suspend') this._edit.suspend = el.checked
      else if (key === 'own') this._edit.own = el.value === 'yes'
      else this._edit[key] = el.value
      return this._render()
    }
    if (el.dataset.popup && this._popup) {
      this._popup[el.dataset.popup] = el.value
      return this._render()
    }
    if (el.dataset.awayRoom) {
      const all = (this._data.rooms || []).map((r) => r.id)
      const ticked = new Set(this._away.rooms || [])
      if (el.checked) ticked.add(el.dataset.awayRoom)
      else ticked.delete(el.dataset.awayRoom)
      this._away.rooms = all.filter((r) => ticked.has(r))
      return this._render()
    }
    if (el.dataset.day !== undefined) {
      f.days[Number(el.dataset.day)].on = el.checked
      return this._render()
    }
    const key = el.dataset.form
    if (!key) return
    f[key] = el.value
    if (key === 'from' && (!f.until || f.until < f.from)) f.until = f.from
    if ((key === 'from' || key === 'until') && f.from && f.until && f.until >= f.from) {
      await this._findDays()
    }
    this._render()
  }

  /** Asks the house which of its days occur in the dates chosen. */
  async _findDays() {
    const f = this._form
    try {
      const answer = await this._service('days_in_dates', { from: f.from, until: f.until }, true)
      f.days = (answer.days || []).map((d) => ({
        day: d.day,
        dates: d.dates,
        on: true,
        name: d.day.replace(/__/g, ' on ').replace(/_(\d)$/, ', day $1').replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase()),
      }))
      this._message = null
    } catch (error) {
      f.days = null
      this._message = { error: error.message || String(error) }
    }
  }

  _save() {
    const f = this._form
    const all = f.days.every((d) => d.on)
    const days = all ? 'all' : f.days.filter((d) => d.on).map((d) => d.day)
    let change
    if (f.mode === 'clock') {
      // A time before the rollover belongs to the end of that night.
      const late = f.clock < this._data.rollover
      change = { kind: 'time', automation: f.automation, time: { kind: 'clock', at: f.clock, ...(late ? { day_offset: 1 } : {}) } }
    } else {
      const minutes = Math.round(Number(f.minutes)) * (f.direction === 'earlier' ? -1 : 1)
      change = { kind: 'time', automation: f.automation, shift_minutes: minutes }
    }
    return this._do(async () => {
      await this._add(change, f.from, f.until, days)
      this._form = this._emptyForm()
    }, 'Saved. The house will go back to its schedule afterwards.')
  }
}

/**
 * The administrator's page: the link to the setup form on the website, and
 * the Ryton Home app's account. Clients do not see this page.
 */
/**
 * The words of a failed request, or '' where it has none: Home Assistant
 * refuses a request whose connection closed with an object that carries no
 * message of its own, which would otherwise print as "[object Object]".
 */
function whyOf(error) {
  if (typeof error === 'string') return error
  const words = error && (error.message || (error.error && error.error.message))
  return typeof words === 'string' && words !== 'Connection lost' ? words : ''
}

class RytonSetupForm extends HTMLElement {
  set panel(panel) {
    this._panel = panel
    this._render()
  }

  set hass(hass) {
    const first = !this._hass
    this._hass = hass
    const button = this.shadowRoot && this.shadowRoot.querySelector('ha-menu-button')
    if (button) button.hass = hass
    if (first) this._loadApp()
  }

  set narrow(narrow) {
    this._narrow = narrow
  }

  connectedCallback() {
    if (!this.shadowRoot) {
      this.attachShadow({ mode: 'open' })
      this.shadowRoot.addEventListener('click', (event) => this._onClick(event))
      // A person's kind of login, chosen from a list.
      this.shadowRoot.addEventListener('change', (event) => {
        const target = event.target.closest('[data-app-role]')
        if (!target || this._busy) return
        const person = target.dataset.appRole
        const role = target.value
        this._appDo(() => this._appService('app_set_role', { person, role }, false))
      })
    }
    this._render()
    if (this._hass) this._loadApp()
    // A set-up code runs out by itself, so the page looks again while one is out.
    this._timer = setInterval(() => {
      if (this._app && this._app.setup) this._loadApp()
    }, 30000)
  }

  disconnectedCallback() {
    clearInterval(this._timer)
    clearTimeout(this._again)
  }

  async _appService(service, data = {}, wantAnswer = true) {
    const answer = await this._hass.callWS({
      type: 'call_service',
      domain: DOMAIN,
      service,
      service_data: data,
      return_response: wantAnswer,
    })
    return answer && answer.response
  }

  async _loadApp() {
    if (!this._hass) return
    try {
      this._app = await this._appService('app_status')
      this._appError = ''
      await this._drawCode()
    } catch (error) {
      // What was read before stays on the page. A request whose connection
      // closed is refused with no words of its own: it is asked again soon.
      const why = whyOf(error)
      this._appError = why
        ? `The app's account could not be read: ${why}`
        : this._app
          ? 'The connection to Home Assistant was lost for a moment. This page shows what it last read.'
          : 'The connection to Home Assistant was lost. Trying again.'
      if (!why) {
        clearTimeout(this._again)
        this._again = setTimeout(() => this._loadApp(), 5000)
      }
    }
    await this._loadSiri()
    this._render()
  }

  /** How the house's Siri bridge stands, with its pairing code drawn while nothing is paired. */
  async _loadSiri() {
    try {
      const siri = await this._appService('siri_status')
      const link = siri && siri.link
      const kept = this._siri && this._siri.link === link ? this._siri.svg : ''
      this._siri = { ...siri, svg: link ? kept || (await this._qrSvg(link)) : '' }
    } catch (error) {
      // A house from before the bridge has no such service.
      this._siri = null
    }
  }

  /**
   * The set-up code as a QR code, for the phone to scan. The drawing is done
   * by a file packed with the integration (see THIRD_PARTY.md); nothing is
   * fetched from the internet. Where it cannot be drawn, the code is still
   * there to be typed.
   */
  async _drawCode() {
    const link = this._app && this._app.setup && this._app.setup.link
    if (!link) {
      this._code = null
      return
    }
    if (this._code && this._code.link === link) return
    this._code = null
    const svg = await this._qrSvg(link)
    this._code = svg ? { link, svg } : null
  }

  /** A link drawn as a QR code, or '' where it cannot be drawn. */
  async _qrSvg(link) {
    try {
      if (!this._qrcode) {
        const file = new URL('./qrcode-generator.js', import.meta.url)
        file.search = new URL(import.meta.url).search
        this._qrcode = (await import(file.href)).default
      }
      const made = this._qrcode(0, 'M')
      made.addData(link)
      made.make()
      const count = made.getModuleCount()
      // The white edge a QR code needs round it to be read.
      const edge = 4
      let path = ''
      for (let row = 0; row < count; row += 1) {
        for (let column = 0; column < count; column += 1) {
          if (made.isDark(row, column)) path += `M${column + edge},${row + edge}h1v1h-1z`
        }
      }
      const size = count + edge * 2
      // Black on white whatever the theme: a phone cannot read light on dark.
      return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${size} ${size}" width="240" height="240" role="img" aria-label="The code as a QR code" shape-rendering="crispEdges" style="border-radius: 8px; flex: none;"><rect width="${size}" height="${size}" fill="#ffffff"/><path d="${path}" fill="#000000"/></svg>`
    } catch (error) {
      return ''
    }
  }

  async _appDo(work) {
    this._busy = true
    this._ask = null
    this._appError = ''
    this._render()
    try {
      await work()
    } catch (error) {
      this._appError = whyOf(error) || 'The connection to Home Assistant was lost. Try again.'
    }
    this._busy = false
    await this._loadApp()
  }

  _onClick(event) {
    const target = event.target.closest('[data-app]')
    if (!target || this._busy) return
    const id = target.dataset.id
    switch (target.dataset.app) {
      case 'ask':
        this._ask = { what: target.dataset.what, id }
        return this._render()
      case 'cancel':
        this._ask = null
        return this._render()
      case 'setup':
        return this._appDo(() => this._appService('app_setup_code'))
      case 'sign-out':
        return this._appDo(() => this._appService('app_sign_out_phone', { phone: id }, false))
      case 'remove':
        return this._appDo(() => this._appService('app_remove_account', {}, false))
      case 'siri-on':
        return this._appDo(() => this._appService('siri_turn_on'))
      case 'siri-off':
        return this._appDo(() => this._appService('siri_turn_off', { forget: false }))
      case 'remove-link':
        return this._appDo(() => this._appService('app_remove_link', { link: id }, false))
      case 'siri-forget':
        return this._appDo(() => this._appService('siri_turn_off', { forget: true }))
      case 'code-back':
        return this._appDo(() => this._appService('app_skip_code', { days: 0 }, false))
      case 'add-person': {
        const email = (this.shadowRoot.querySelector('#app-person-email') || {}).value || ''
        const role = (this.shadowRoot.querySelector('#app-person-role') || {}).value || 'member'
        if (!email.trim()) {
          this._appError = 'Enter the email of the person to add.'
          return this._render()
        }
        return this._appDo(() => this._appService('app_add_person', { email: email.trim(), role }, false))
      }
      case 'kiosk-code': {
        // A wall tablet is set up with a code, and has no account (Nosson, 19 December 2026).
        const name = ((this.shadowRoot.querySelector('#app-kiosk-name') || {}).value || '').trim()
        if (!name) {
          this._appError = 'Give the tablet a name, as Kitchen tablet.'
          return this._render()
        }
        return this._appDo(async () => {
          this._kiosk = await this._appService('app_kiosk_code', { name })
          this._kiosk.svg = await this._qrSvg(this._kiosk.link)
        })
      }
      case 'rename-kiosk': {
        const name = ((this.shadowRoot.querySelector(`[data-kiosk-name="${id}"]`) || {}).value || '').trim()
        if (!name) return undefined
        return this._appDo(() => this._appService('app_rename_kiosk', { person: id, name }, false))
      }
      case 'remove-person':
        return this._appDo(() => this._appService('app_remove_person', { person: id }, false))
      default:
        return undefined
    }
  }

  _when(iso, withDate = true) {
    if (!iso) return 'never'
    const at = new Date(iso)
    const time = at.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
    return withDate ? `${at.toLocaleDateString([], { day: 'numeric', month: 'short', year: 'numeric' })}, ${time}` : time
  }

  /** A button that asks first: pressed once it shows what will happen, with Yes and Cancel. */
  _asking(what, id, button, warning, yes, action) {
    const ask = this._ask
    if (ask && ask.what === what && (ask.id || '') === (id || '')) {
      return `<div class="row"><span>${esc(warning)}</span>
        <button class="btn danger" data-app="${action}" data-id="${esc(id || '')}">${esc(yes)}</button>
        <button class="btn ghost" data-app="cancel">Cancel</button></div>`
    }
    return `<button class="btn ghost" data-app="ask" data-what="${what}" data-id="${esc(id || '')}" ${this._busy ? 'disabled' : ''}>${esc(button)}</button>`
  }

  _appCard() {
    const app = this._app
    const error = this._appError ? `<p class="error" role="alert">${esc(this._appError)}</p>` : ''
    if (!app) {
      return `<section class="card"><h2>The Ryton Home app</h2>${error || '<p class="muted">Reading the house…</p>'}</section>`
    }
    const addresses = `
      <div class="facts">
        <span class="muted">At home</span>
        <span>${app.home ? esc(app.home) : '<span class="error">Home Assistant gave no address. Set its local network address under Settings, System, Network.</span>'}</span>
        <span class="muted">From outside</span>
        <span>${app.outside ? esc(app.outside) : 'None. The app will work only at home until an outside address is entered in the setup form\'s Settings and published.'}</span>
      </div>`
    const paired = app.paired
      ? ''
      : '<p class="muted">This house is not paired with the website, so it cannot email a code: only the first phone can be set up.</p>'

    let setup = ''
    if (app.setup) {
      setup = `
        <div class="card">
          <h3>Set-up code</h3>
          <div class="row" style="align-items: flex-start; gap: 16px;">
            ${this._code && this._code.link === app.setup.link ? this._code.svg : ''}
            <div style="flex: 1 1 240px; display: grid; gap: 10px;">
              ${
                this._code && this._code.link === app.setup.link
                  ? '<p style="margin: 0;">In the Ryton Home app, choose <strong>Scan the set-up code</strong> and point the phone at this.</p><p class="muted" style="margin: 0;">Or choose <strong>Enter manually</strong>, and type this code and the house&#39;s address at home, below.</p>'
                  : '<p style="margin: 0;">In the Ryton Home app, choose <strong>Enter manually</strong>, and type this code and the house&#39;s address at home, below.</p>'
              }
              <p style="font-size: 1.8rem; font-weight: 700; letter-spacing: 0.08em; margin: 0;">${esc(app.setup.code)}</p>
              <p class="muted" style="margin: 0;">Good until ${esc(this._when(app.setup.until, false))}, for one phone. Making a new code ends this one.</p>
            </div>
          </div>
          ${app.setup.replaces ? '<p class="error">Using this code starts over: the new email and password become the only login, everyone below is removed, and every phone is signed out.</p>' : ''}
        </div>`
    }

    let account
    if (app.account) {
      const phoneLine = (phone) => `
            <div class="line" style="cursor: default; padding-left: 16px;">
              <span><strong>${esc(phone.name)}</strong><br><span class="muted">Signed in ${esc(this._when(phone.added))} · last used ${esc(this._when(phone.last_used))}</span></span>
              ${this._asking('sign-out', phone.id, 'Sign out', 'Sign this phone out?', 'Yes, sign it out', 'sign-out')}
            </div>`
      // Each person's own login (integration 0.52.0); an older house sends one account and its phones.
      const roles = [
        ['owner', 'Owner'],
        ['member', 'Member'],
      ]
      const roleList = (person) =>
        `<select data-app-role="${esc(person.id)}" ${this._busy ? 'disabled' : ''} aria-label="Kind of login">${roles
          .map(([value, label]) => `<option value="${value}" ${person.role === value ? 'selected' : ''}>${label}</option>`)
          .join('')}</select>`
      const phones = app.people
        ? app.people
            .filter((person) => !person.kiosk)
            .map(
              (person) => `
            <div class="line" style="cursor: default;">
              <span><strong>${esc(person.email)}</strong><br><span class="muted">${person.invited ? 'Added, not joined yet' : `Joined ${esc(this._when(person.made))}`}</span></span>
              ${roleList(person)}
              ${this._asking('remove-person', person.id, 'Remove', `Remove ${person.email}? Every phone of theirs is signed out.`, 'Yes, remove', 'remove-person')}
            </div>
            ${(person.phones || []).map(phoneLine).join('') || (person.invited ? '' : '<p class="muted" style="padding-left: 16px;">No phone is signed in.</p>')}`,
            )
            .join('')
        : app.phones.length
          ? app.phones.map(phoneLine).join('')
          : '<p class="muted">No phone is signed in.</p>'
      const adding = app.people
        ? `<h3>Add a person</h3>
          <p class="muted">They are emailed that they were added, and join from their phone with <strong>I was added to a home</strong>. An owner adds and removes people; a member has the whole app but not people. A wall tablet is set up under Kiosks, below.</p>
          <div class="row">
            <input id="app-person-email" type="email" placeholder="Their email" autocomplete="off" style="flex: 1 1 220px; padding: 8px;">
            <select id="app-person-role" aria-label="Kind of login">${roles
              .map(([value, label]) => `<option value="${value}" ${value === 'member' ? 'selected' : ''}>${label}</option>`)
              .join('')}</select>
            <button class="btn" data-app="add-person" ${this._busy ? 'disabled' : ''}>Add</button>
          </div>`
        : ''
      // Left out by the service app_skip_code, for someone who has to look the app over.
      const noCode = app.no_code_until
        ? `<div class="card">
            <p class="error" style="margin: 0;">Until ${esc(this._when(app.no_code_until))}, a phone signs in with the email and the password alone: no code is emailed. An older copy of the app still shows its page for the code, and whatever is typed there signs the phone in. After that date the code is asked for again by itself.</p>
            <div class="row">${this._asking('code-back', '', 'Ask for the emailed code again…', 'From now on a phone that signs in is emailed a code again.', 'Yes, ask for the code', 'code-back')}</div>
          </div>`
        : ''
      account = `
        <p>${app.people ? 'Each person signs in with their own email and password, and a code sent to that email. A later phone needs no set-up code.' : `The account's email is <strong>${esc(app.email)}</strong>. Another phone signs in with that email, the password, and a code sent to the email. It needs no set-up code.`}</p>
        ${noCode}
        <h3>${app.people ? 'People and their phones' : 'Phones signed in'}</h3>
        ${phones}
        ${adding}
        <div class="row">
          ${this._asking('setup', '', 'Start over with a new account…', 'This makes a set-up code. Once it is used, everyone is removed and every phone is signed out.', 'Make the code', 'setup')}
          ${this._asking('remove', '', app.people ? 'Remove everyone…' : 'Remove the account…', 'This removes every login and signs every phone out. The app cannot be used until a login is made again.', 'Yes, remove it', 'remove')}
        </div>`
    } else {
      account = `
        <p>This house has no account for the app yet. The first phone makes it: press the button, and scan the code with the Ryton Home app.</p>
        <div class="row"><button class="btn" data-app="setup" ${this._busy ? 'disabled' : ''}>${app.setup ? 'Make a new set-up code' : 'Set up the app'}</button></div>`
    }

    // Kiosks: wall tablets set up with a code, with no account of their own.
    const kiosk = this._kiosk
    const kioskCode =
      kiosk && new Date(kiosk.until) > new Date()
        ? `<div class="card">
            <h3>Kiosk code for ${esc(kiosk.name)}</h3>
            <div class="row" style="align-items: flex-start; gap: 16px;">
              ${kiosk.svg || ''}
              <div style="flex: 1 1 240px; display: grid; gap: 10px;">
                <p style="margin: 0;">On the tablet, in the Ryton Home app, choose <strong>Scan the set-up code</strong> and point it at this, or choose <strong>Enter manually</strong> and type this code and the house&#39;s address.</p>
                <p style="font-size: 1.8rem; font-weight: 700; letter-spacing: 0.08em; margin: 0;">${esc(kiosk.code)}</p>
                <p class="muted" style="margin: 0;">Good until ${esc(this._when(kiosk.until, false))}, for one tablet.</p>
              </div>
            </div>
          </div>`
        : ''
    const kioskList = (app.people || [])
      .filter((person) => person.kiosk)
      .map(
        (person) => `
            <div class="line" style="cursor: default;">
              <span><input data-kiosk-name="${esc(person.id)}" type="text" value="${esc(person.name || 'Kiosk')}" aria-label="The kiosk's name" style="padding: 6px; font-weight: 600;"> <button class="btn ghost" data-app="rename-kiosk" data-id="${esc(person.id)}" ${this._busy ? 'disabled' : ''}>Rename</button><br><span class="muted">Set up ${esc(this._when(person.made))}</span></span>
              ${this._asking('remove-person', person.id, 'Remove', `Remove ${person.name || 'this kiosk'}? The tablet is signed out.`, 'Yes, remove', 'remove-person')}
            </div>`,
      )
      .join('')
    const kiosks = `
        <h3>Kiosks</h3>
        <p class="muted">A wall tablet needs no account. Name it, make a code, and scan the code with the Ryton Home app on the tablet.</p>
        ${kioskList}
        <div class="row">
          <input id="app-kiosk-name" type="text" placeholder="Kitchen tablet" autocomplete="off" style="flex: 1 1 220px; padding: 8px;">
          <button class="btn" data-app="kiosk-code" ${this._busy ? 'disabled' : ''}>Make a kiosk code</button>
        </div>
        ${kioskCode}`

    return `<section class="card">
        <h2>The Ryton Home app</h2>
        ${error}
        ${setup}
        ${account}
        ${kiosks}
        <h3>This house's addresses</h3>
        ${addresses}
        ${paired}
      </section>`
  }

  /** Google Home and Alexa: the links owners made, each ended here (an owner does it in the app). */
  _linksCard() {
    const app = this._app
    // A house from before the links sends none, and has nothing to show.
    if (!app || !Array.isArray(app.links)) return ''
    const names = { google: 'Google Home', alexa: 'Alexa' }
    const lines = app.links.map((link) => {
      const name = names[link.service] || link.name || 'An assistant'
      const used = link.last_used ? `last used ${esc(this._when(link.last_used))}` : 'not used yet'
      return `
        <div class="line" style="cursor: default;">
          <span><strong>${esc(name)}</strong><br><span class="muted">Linked by ${esc(link.email || 'an owner')} ${esc(this._when(link.added))} · ${used}</span></span>
          ${this._asking('remove-link', link.id, 'Remove', `Remove this link? ${name} can no longer control this home until an owner links it again.`, 'Yes, remove', 'remove-link')}
        </div>`
    })
    return `<section class="card">
        <h2>Google Home and Alexa</h2>
        ${lines.length ? lines.join('') : '<p>Not linked. An owner links this home in the Google Home app or the Alexa app, with a code the house emails them.</p>'}
        <p class="muted">Every command is refused from candle lighting until havdalah. Unlocking and disarming are never done by voice.</p>
      </section>`
  }

  /** Siri: the house's own bridge for Apple's Home app, with its pairing code. */
  _siriCard() {
    const siri = this._siri
    if (!siri) return ''
    const disabled = this._busy ? 'disabled' : ''
    const problem = siri.problem ? `<p class="error">${esc(siri.problem)}</p>` : ''
    const calendar = siri.calendar_problem
      ? `<p class="error">The house cannot tell whether it is Shabbos or Yom Tov, so every command is refused: ${esc(siri.calendar_problem)}</p>`
      : ''
    const leftOut = (siri.left_out || []).length
      ? `<p class="muted">${siri.left_out.length} more do not fit: a bridge takes 149 devices.</p>`
      : ''
    let body
    if (!siri.on) {
      body = `
        <p>Off. Turned on, the house offers its devices to Apple's Home app, so that Siri can control them. An owner can also do this in the Ryton Home app, under Settings, Voice control.</p>
        <div class="row"><button class="btn" data-app="siri-on" ${disabled}>Turn on</button></div>`
    } else if (!siri.running) {
      body = `
        <p>Turned on, and not running.</p>
        <div class="row"><button class="btn" data-app="siri-on" ${disabled}>Start again</button>
        <button class="btn ghost" data-app="siri-off" ${disabled}>Turn off</button></div>`
    } else if (!siri.paired) {
      body = `
        <p>On, and not yet added to an Apple Home. In Apple's Home app: Add Accessory, then scan this code, or choose More Options, "Ryton Home", and enter it.</p>
        <div class="row" style="align-items: center;">
          ${siri.svg || ''}
          <div><div style="font-size: 28px; font-weight: 700; letter-spacing: 2px;">${esc(siri.code || '')}</div>
          <p class="muted">${esc(String(siri.devices))} devices will be offered.</p></div>
        </div>
        ${leftOut}
        <div class="row"><button class="btn ghost" data-app="siri-off" ${disabled}>Turn off</button></div>`
    } else {
      body = `
        <p>On, and added to an Apple Home. ${esc(String(siri.devices))} devices are offered.</p>
        ${leftOut}
        <div class="row">
          <button class="btn ghost" data-app="siri-off" ${disabled}>Turn off</button>
          ${this._asking('siri-forget', '', 'Remove from Siri', "Remove from Siri? The bridge is turned off and its pairing forgotten. Remove \"Ryton Home\" in Apple's Home app as well.", 'Yes, remove', 'siri-forget')}
        </div>`
    }
    return `<section class="card">
        <h2>Siri</h2>
        ${problem}
        ${calendar}
        ${body}
        <p class="muted">Every command is refused from candle lighting until havdalah. A device is kept out of voice control in the app's Device settings.</p>
      </section>`
  }

  _render() {
    if (!this.shadowRoot) return
    const url = (this._panel && this._panel.config && this._panel.config.url) || ''
    this.shadowRoot.innerHTML = `
      <style>${STYLE}</style>
      <div class="bar"><ha-menu-button></ha-menu-button><span>Ryton setup form</span></div>
      <main>
        <section class="card">
          <h2>The setup form</h2>
          <p>This house's schedule is set up on the Ryton Home Automations website. It opens in a new tab and needs the installer's login.</p>
          <div><a class="btn" href="${esc(url)}" target="_blank" rel="noopener noreferrer">Open the setup form</a></div>
        </section>
        ${this._appCard()}
        ${this._siriCard()}
        ${this._linksCard()}
      </main>`
    const button = this.shadowRoot.querySelector('ha-menu-button')
    if (button) {
      button.hass = this._hass
      button.narrow = this._narrow
    }
  }
}

if (!customElements.get('ryton-client-view')) customElements.define('ryton-client-view', RytonClientView)
if (!customElements.get('ryton-setup-form')) customElements.define('ryton-setup-form', RytonSetupForm)
