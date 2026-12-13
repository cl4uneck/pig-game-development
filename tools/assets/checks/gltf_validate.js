const path = process.argv[2], mod = process.argv[3];
const v = require(mod);
const fs = require('fs');
const nodePath = require('path');
const base = nodePath.resolve(nodePath.dirname(path));
// Relative buffers and images of a .gltf are read from the model's folder; a missing or escaping uri rejects,
// which the validator reports as IO_ERROR (a real error), not as a wrapper crash.
const externalResourceFunction = uri => new Promise((resolve, reject) => {
  const file = nodePath.resolve(base, decodeURIComponent(uri));
  if (file !== base && !file.startsWith(base + nodePath.sep)) return reject(new Error('uri outside the model folder: ' + uri));
  fs.readFile(file, (e, data) => e ? reject(e) : resolve(new Uint8Array(data)));
});
v.validateBytes(new Uint8Array(fs.readFileSync(path)), {uri: nodePath.basename(path), externalResourceFunction}).then(r => {
  console.log(JSON.stringify({errors: r.issues.numErrors, warnings: r.issues.numWarnings, generator: r.info && r.info.generator}));
  process.exit(r.issues.numErrors ? 1 : 0);
}).catch(e => { console.error(e); process.exit(2); });
