import { readFileSync } from 'node:fs';
import { dirname, extname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { setImmediate } from 'node:timers/promises';
import { createContext, runInContext } from 'node:vm';
import { webcrypto } from 'node:crypto';
import { afterEach } from 'node:test';
import ts from 'typescript';
import { compileScript, parse } from 'vue/compiler-sfc';
import * as vue from 'vue';

const extensionRoot = fileURLToPath(new URL('../../', import.meta.url));
const mountedApps = new Set();

afterEach(() => {
  for (const app of mountedApps) app.unmount();
  mountedApps.clear();
});

// Execute the production modules with browser boundaries replaced. Vue itself
// remains real, including its reactive scheduler and component lifecycle.
export function load(file, imports = {}, globals = {}) {
  const entry = resolve(extensionRoot, file);
  const modulePath = value => extname(value) ? value : value + '.ts';
  const replacements = new Map(Object.entries(imports).filter(([name]) => name.startsWith('.'))
    .map(([name, value]) => [modulePath(resolve(dirname(entry), name)), value]));
  const modules = new Map();
  const context = createContext({
    URL, URLSearchParams, AbortSignal, console, crypto: webcrypto, TextEncoder,
    setTimeout, clearTimeout, ...globals,
  });
  function readModule(filename) {
    if (replacements.has(filename)) return replacements.get(filename);
    if (modules.has(filename)) return modules.get(filename).exports;
    if (filename.endsWith('.css')) return {};
    let source = readFileSync(filename, 'utf8');
    if (filename.endsWith('.vue')) source = compileScript(parse(source).descriptor, { id: 'regression' }).content;
    const code = ts.transpileModule(source, {
      compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
    }).outputText;
    const module = { exports: {} };
    modules.set(filename, module);
    const require = name => {
      if (Object.hasOwn(imports, name) && !name.startsWith('.')) return imports[name];
      if (name === 'vue') return vue;
      if (name.startsWith('.')) return readModule(modulePath(resolve(dirname(filename), name)));
      throw new Error('Unexpected import: ' + name);
    };
    runInContext('(function(exports, require, module) {\n' + code + '\n})', context, { filename })(module.exports, require, module);
    return module.exports;
  }
  return readModule(entry);
}

export const config = load('src/backend-config.ts');
export const A = 'https://a.example/revisit';
export const B = 'https://b.example';
export const url = 'https://zhuanlan.zhihu.com/p/123';
export const finding = { segmentId: 'one', quote: 'old text', summary: 'changed', affectedVersions: '2+', suggestion: 'new text', evidenceUrl: 'https://docs.example' };
export const correction = { ...finding, id: 'one', sourceUrl: url };
export const defer = () => { let resolve; const promise = new Promise(done => { resolve = done; }); return { promise, resolve }; };
export async function flush() {
  for (let i = 0; i < 4; i++) { await vue.nextTick(); await setImmediate(); }
}

function event() {
  const listeners = new Set();
  return {
    addListener: cb => listeners.add(cb),
    removeListener: cb => listeners.delete(cb),
    emit: (...args) => { for (const cb of listeners) cb(...args); },
    get size() { return listeners.size; },
    get latest() { return [...listeners].at(-1); },
  };
}

export function harness() {
  const events = { storage: event(), runtime: event(), updated: event(), activated: event() };
  const store = { backendUrl: A };
  const calls = [];
  const scrolls = [];
  const browser = {
    storage: {
      local: { get: async () => ({ ...store }), set: async value => { Object.assign(store, value); } },
      session: { get: async () => ({}), remove: async () => {} },
      onChanged: events.storage,
    },
    permissions: { request: async () => true, contains: async () => true },
    runtime: {
      onMessage: events.runtime,
      sendMessage: async message => { calls.push(message); return { corrections: [], findings: [] }; },
    },
    tabs: {
      query: async () => [{ id: 1, url }],
      sendMessage: async (_id, message) => message.type === 'page-content'
        ? { url, title: 'Tutorial', segments: [{ id: 'one', text: 'old text' }], selection: '' } : [],
      onUpdated: events.updated, onActivated: events.activated,
    },
    sidePanel: { setPanelBehavior: async () => {}, open: async () => {} },
    get message() { return events.runtime.latest; },
  };
  return {
    browser, store, calls, events, scrolls,
    change: backendUrl => {
      store.backendUrl = backendUrl;
      events.storage.emit({ backendUrl: { newValue: backendUrl } }, 'local');
    },
  };
}

const renderer = vue.createRenderer({
  insert(child, parent) { child.parent = parent; (parent.children ??= []).push(child); },
  remove(child) {
    const children = child.parent?.children;
    if (children) children.splice(children.indexOf(child), 1);
  },
  createElement: tag => ({ tag, children: [] }),
  createText: text => ({ text }), createComment: text => ({ text }),
  setText(node, text) { node.text = text; }, setElementText(node, text) { node.text = text; },
  parentNode: node => node.parent, nextSibling: () => null, patchProp() {},
});

export async function mountSetup(setup) {
  let state;
  const app = renderer.createApp({
    setup(props, context) { state = setup(props, context); return () => null; },
  });
  app.mount({ children: [] });
  mountedApps.add(app);
  await flush();
  return {
    state,
    unmount() { app.unmount(); mountedApps.delete(app); },
  };
}

export async function view(file, h) {
  const component = load(file, { 'wxt/browser': { browser: h.browser } }, {
    window: { scrollTo: options => h.scrolls.push(options) },
  });
  const mounted = await mountSetup(component.default.setup);
  return Object.assign(mounted.state, { unmount: mounted.unmount });
}

export async function legacyPanel(h, module, hook) {
  const imports = { 'wxt/browser': { browser: h.browser } };
  const { usePageSession } = load('src/sidepanel/use-page-session.ts', imports);
  const useLegacy = load(`src/sidepanel/${module}.ts`, imports)[hook];
  const mounted = await mountSetup(() => {
    const session = usePageSession(h.browser);
    return { ...session, ...useLegacy(session, h.browser, false) };
  });
  return Object.assign(mounted.state, { unmount: mounted.unmount });
}

export function contentHarness(h, blocks = ['intro', 'old text']) {
  const location = { href: url };
  const timers = new Map();
  const renders = [];
  const located = [];
  const locatedTargets = [];
  const events = new Map();
  let onMutation;
  class ElementFixture {
    nodeType = 1;
    constructor(marker = false) { this.marker = marker; }
    matches() { return this.marker; }
    closest() { return this; }
  }
  let selection = '';
  let nextTimer = 0;
  const globals = {
    setTimeout: cb => { timers.set(++nextTimer, cb); return nextTimer; },
    clearTimeout: id => timers.delete(id),
  };
  const script = load('entrypoints/content.ts', {
    'wxt/browser': { browser: h.browser },
    '../src/content': {
      checkedQuotePosition: load('src/content.ts').checkedQuotePosition,
      readContentRuns: () => blocks.map((text, index) => ({ text, target: index + 1 })),
      readDiagnosisSelection: () => selection,
      renderCorrections: rows => renders.push(rows), findCorrectionTarget: () => true,
      locateCorrection: (item, target) => { located.push(item); locatedTargets.push(target); return true; },
    },
  }, {
    ...globals, defineContentScript: value => value, location,
    document: { body: {}, querySelector: () => null, title: '教程', getSelection: () => ({ isCollapsed: !selection }) },
    window: { setTimeout: globals.setTimeout, getSelection: () => 'old text' },
    HTMLElement: ElementFixture,
    MutationObserver: class {
      constructor(callback) { onMutation = callback; }
      observe() {}
      disconnect() {}
    },
  });
  script.default.main({
    addEventListener(_target, name, cb) { events.set(name, cb); },
    onInvalidated() {},
  });
  const listener = h.browser.message;
  return {
    renders, located, locatedTargets,
    navigate(href) { location.href = href; events.get('wxt:locationchange')(); },
    mutateBody({ marker = false } = {}) {
      onMutation([{ type: 'childList', target: new ElementFixture(), addedNodes: [new ElementFixture(marker)], removedNodes: [] }]);
    },
    select(quote) { selection = quote; events.get('selectionchange')(); },
    send(message) { let response; listener(message, {}, value => { response = value; }); return response; },
    async tick() {
      const scheduled = [...timers.values()];
      timers.clear();
      for (const cb of scheduled) cb();
      await flush();
    },
  };
}
