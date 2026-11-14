import { readFileSync } from 'node:fs';
import { dirname, extname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';

// Bundle the production DOM adapter and its local dependencies into the HTML
// fixture, so the browser test follows module extraction without mocking it.
export function browserModule(file) {
  const root = fileURLToPath(new URL('../../', import.meta.url));
  const modules = new Map();
  function visit(filename) {
    if (modules.has(filename)) return;
    const { outputText } = ts.transpileModule(readFileSync(filename, 'utf8'), {
      compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
    });
    const imports = {};
    modules.set(filename, { code: outputText, imports });
    for (const match of outputText.matchAll(/\brequire\("([^"]+)"\)/g)) {
      const name = match[1];
      if (!name.startsWith('.')) throw new Error('Unexpected browser dependency: ' + name);
      const target = resolve(dirname(filename), extname(name) ? name : name + '.ts');
      imports[name] = target;
      visit(target);
    }
  }
  const entry = resolve(root, file);
  visit(entry);
  const factories = [...modules].map(([name, { code, imports }]) =>
    `${JSON.stringify(name)}: [function(exports, require) {\n${code}\n}, ${JSON.stringify(imports)}]`);
  return `(function() {
    const definitions = {${factories.join(',\n')}};
    const cache = {};
    function load(name) {
      if (cache[name]) return cache[name];
      const exports = cache[name] = {};
      const [factory, imports] = definitions[name];
      factory(exports, key => load(imports[key]));
      return exports;
    }
    return load(${JSON.stringify(entry)});
  })()`;
}
