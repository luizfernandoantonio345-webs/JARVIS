// Globo (globe.gl) + propagacao de orbitas (satellite.js).
// satellite.js 7 reexporta no indice um build WebAssembly para Node; aqui
// entram so as funcoes JS de SGP4 que o navegador precisa.
export { default as Globe } from 'globe.gl';
export { twoline2satrec } from '../node_modules/satellite.js/dist/io.js';
export { propagate, gstime } from '../node_modules/satellite.js/dist/propagation.js';
export { eciToGeodetic, degreesLat, degreesLong } from '../node_modules/satellite.js/dist/transforms.js';
