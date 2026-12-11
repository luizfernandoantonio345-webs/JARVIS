// facecap.glb (meshopt + KTX2) -> glb simples: sem WebAssembly no navegador
import { NodeIO } from '@gltf-transform/core';
import { ALL_EXTENSIONS } from '@gltf-transform/extensions';
import { prune } from '@gltf-transform/functions';
import { MeshoptDecoder } from 'meshoptimizer';
await MeshoptDecoder.ready;
const io = new NodeIO().registerExtensions(ALL_EXTENSIONS).registerDependencies({ 'meshopt.decoder': MeshoptDecoder });
const doc = await io.read(process.argv[2]);
for (const t of doc.getRoot().listTextures()) t.dispose();
for (const e of doc.getRoot().listExtensionsUsed())
  if (['EXT_meshopt_compression', 'KHR_texture_basisu', 'KHR_texture_transform'].includes(e.extensionName)) e.dispose();
await doc.transform(prune());
doc.getRoot().getAsset().copyright = 'Face Cap (Bannaflak), via three.js examples';
await io.write(process.argv[3], doc);
console.log('extensoes:', doc.getRoot().listExtensionsUsed().map((e) => e.extensionName));
