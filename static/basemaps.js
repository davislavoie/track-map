// The three base maps. Winter: bare trees on snow (app/features/winter.py). Satellite: Esri, in summer. Topo: our own quiet style.
// Names, roads and trails come from OpenFreeMap (OpenStreetMap data), contours are worked out in the browser from height tiles.
import mlcontour from './vendor/maplibre-contour.mjs';
import { AREA } from './area.js';

const OSM = '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors';
const DEM = 'https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png';
const FONT = ['Noto Sans Regular'], BOLD = ['Noto Sans Bold'], ITALIC = ['Noto Sans Italic'];

export const BASES = ['winter', 'satellite', 'mono', 'topo'];   // mono: our winter imagery in black and white with light-and-shadow relief, like Strava's 2D (31 Dec)
// Vermont's leaf-off orthophotos (VCGI, flown in spring), by year: [label, deepest zoom with its own pixels]
const VCGI = 'https://maps.vcgi.vermont.gov/arcgis/rest/services/EGC_services';
// Photos for everywhere else. Esri's fall under its licence agreement, with nothing found that allows a public site without an account, so the
// public map uses the government's (free to use, but no closer than zoom 16) and Vermont's own spring photos from there on.
const PUBLIC = 'public' in (globalThis.document?.documentElement?.dataset || {});
const WORLD = PUBLIC
  ? { tiles: ['https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer/tile/{z}/{y}/{x}'], maxzoom: 16, credit: 'USDA, <a href="https://www.usgs.gov/programs/national-geospatial-program/national-map">USGS The National Map</a>: Orthoimagery' }
  : { tiles: ['https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'], maxzoom: 19, credit: '© Esri, Maxar, Earthstar Geographics' };
export const PHOTOS = { 2024: [30, 19], 2023: [15, 20], 2022: [30, 19] };
const LOOK = {
  // text, halo; road, its edge; trail, its edge; contour, its strength, its edge (pictures only, so lines read on any ground); water name
  winter: { text: '#202125', halo: 'rgba(255,255,255,.92)', road: '#46505e', thin: .6, trail: '#3b4148', trailEdge: 'rgba(255,255,255,.7)', shade: .32, contour: '#9a5a2e', lines: .45, contourEdge: 'rgba(255,255,255,.3)', water: '#1d4f7c', stream: '#5b98e0', streamEdge: 'rgba(255,255,255,.4)' },
  satellite: { text: '#ffffff', halo: 'rgba(20,24,28,.85)', road: '#ffffff', thin: .55, trail: '#f2f2f2', trailEdge: 'rgba(0,0,0,.5)', shade: .25, contour: '#ffffff', lines: .5, contourEdge: 'rgba(0,0,0,.25)', water: '#d6e9f8', stream: '#79aef0', streamEdge: 'rgba(0,0,0,.35)' },
  mono: { text: '#202125', halo: 'rgba(255,255,255,.92)', road: '#46505e', thin: .6, trail: '#3b4148', trailEdge: 'rgba(255,255,255,.7)', shade: .32, contour: '#9a5a2e', lines: .45, contourEdge: 'rgba(255,255,255,.3)', water: '#1d4f7c', stream: '#5b98e0', streamEdge: 'rgba(255,255,255,.4)' },
  topo: { text: '#3a3b3f', halo: 'rgba(255,255,255,.9)', road: '#ffffff', edge: '#c3ccd4', trail: '#7b7f86', trailEdge: 'rgba(255,255,255,.7)', contour: '#86735c', lines: .5, water: '#4f7c9d', stream: '#6fa0c8' },
  dark: { text: '#d9dbe0', halo: 'rgba(32,33,37,.9)', road: '#5a5c63', edge: '#2a2b30', trail: '#a9adb4', trailEdge: 'rgba(32,33,37,.7)', contour: '#a59a8c', lines: .25, water: '#8fb4d0', stream: '#3f6f96' },
};

let dem = null;
export function setup(maplibregl) {
  dem = new mlcontour.DemSource({ url: DEM, encoding: 'terrarium', maxzoom: 13, worker: true, cacheSize: 120, timeoutMs: 15000 });
  dem.setupMaplibre(maplibregl);
}

const z = (...stops) => ['interpolate', ['linear'], ['zoom'], ...stops];
const cls = (...k) => ['match', ['get', 'class'], k, true, false];

function contours(c, feet) {
  const e = c.contourEdge, width = e ? [1.5, .8] : [1.1, .55];       // [index line, other lines]; a little heavier on pictures
  const w = add => ['match', ['get', 'level'], 1, width[0] + add, width[1] + add];
  return [
    ...(e ? [{ id: 'c-edge', type: 'line', source: 'contours', 'source-layer': 'contours', minzoom: 11,
      paint: { 'line-color': e, 'line-opacity': z(11, .6, 13, 1), 'line-width': w(1.4) } }] : []),
    { id: 'c-line', type: 'line', source: 'contours', 'source-layer': 'contours', minzoom: 11,
      paint: { 'line-color': c.contour, 'line-opacity': z(11, c.lines * (e ? .8 : .5), 14, c.lines), 'line-width': w(0) } },
    { id: 'c-name', type: 'symbol', source: 'contours', 'source-layer': 'contours', minzoom: 13, filter: ['>', ['get', 'level'], 0],
      layout: { 'symbol-placement': 'line', 'text-field': ['concat', ['number-format', ['get', 'ele'], {}], feet ? ' ft' : ' m'], 'text-size': 10, 'text-font': FONT, 'symbol-spacing': 320 },
      paint: { 'text-color': c.contour, 'text-halo-color': c.halo, 'text-halo-width': 1.2 } },
  ];
}

/** Roads (ids start with "r-"), trails, peaks and names ("n-"), drawn over any picture. */
function names(c, feet) {
  // On a picture the roads are already there: one thin see-through line is enough. Only the drawn map gets real streets.
  const road = (id, filter, from, width, extra = {}) => c.thin ? [
    { id: `r-${id}`, type: 'line', source: 'osm', 'source-layer': 'transportation', minzoom: id === 'minor' ? 14 : from, filter, layout: { 'line-join': 'round' },
      paint: { 'line-color': c.road, 'line-opacity': c.thin * (id === 'minor' ? .55 : 1), 'line-width': z(...width.map((v, i) => (i % 2 ? Math.max(.5, v * .28) : v))) } },
  ] : [
    { id: `r-${id}-edge`, type: 'line', source: 'osm', 'source-layer': 'transportation', minzoom: from, filter, layout: { 'line-join': 'round' }, paint: { 'line-color': c.edge, 'line-width': z(...width.map((v, i) => (i % 2 ? v + 1.6 : v))), ...extra } },
    { id: `r-${id}`, type: 'line', source: 'osm', 'source-layer': 'transportation', minzoom: from, filter, layout: { 'line-join': 'round', 'line-cap': 'round' }, paint: { 'line-color': c.road, 'line-width': z(...width), ...extra } },
  ];
  const name = ['coalesce', ['get', 'name_en'], ['get', 'name']];
  const label = (id, layer, filter, o) => ({
    id: `n-${id}`, type: 'symbol', source: 'osm', 'source-layer': layer, ...(filter && { filter }), ...(o.minzoom && { minzoom: o.minzoom }), ...(o.maxzoom && { maxzoom: o.maxzoom }),
    layout: { 'text-field': o.field || name, 'text-font': o.font || FONT, 'text-size': o.size || 12, 'text-max-width': 8, ...o.layout },
    paint: { 'text-color': o.color || c.text, 'text-halo-color': c.halo, 'text-halo-width': o.halo || 1.5, ...o.paint },
  });
  const river = cls('river', 'canal'), brook = ['!', river];
  const water = [
    ...(c.streamEdge ? [{ id: 'w-river-edge', type: 'line', source: 'osm', 'source-layer': 'waterway', minzoom: 8, filter: river, layout: { 'line-join': 'round', 'line-cap': 'round' }, paint: { 'line-color': c.streamEdge, 'line-width': z(8, 1.2, 12, 2.2, 16, 3.8) } },
      { id: 'w-stream-edge', type: 'line', source: 'osm', 'source-layer': 'waterway', minzoom: 12, filter: brook, layout: { 'line-join': 'round', 'line-cap': 'round' }, paint: { 'line-color': c.streamEdge, 'line-opacity': z(12, 0, 13, 1), 'line-width': z(12, 1, 16, 2.2) } }] : []),
    { id: 'w-river', type: 'line', source: 'osm', 'source-layer': 'waterway', minzoom: 8, filter: river, layout: { 'line-join': 'round', 'line-cap': 'round' }, paint: { 'line-color': c.stream, 'line-width': z(8, .7, 12, 1.3, 16, 2.4) } },
    { id: 'w-stream', type: 'line', source: 'osm', 'source-layer': 'waterway', minzoom: 12, filter: brook, layout: { 'line-join': 'round', 'line-cap': 'round' }, paint: { 'line-color': c.stream, 'line-opacity': z(12, 0, 13, .9), 'line-width': z(12, .5, 16, 1.2) } },
  ];
  return [
    ...water,
    ...road('minor', cls('minor', 'service', 'track'), 12.5, [12.5, .6, 15, 2.2, 18, 8]),
    ...road('major', cls('secondary', 'tertiary'), 9, [9, .6, 12, 1.6, 15, 4, 18, 12]),
    ...road('main', cls('motorway', 'trunk', 'primary'), 6, [6, .7, 10, 1.8, 14, 4.5, 18, 15]),
    { id: 'n-trail-edge', type: 'line', source: 'osm', 'source-layer': 'transportation', minzoom: 10.5, filter: cls('path'), paint: { 'line-color': c.trailEdge, 'line-opacity': z(10.5, 0, 11.5, 1), 'line-width': z(10.5, 2, 13, 3.6, 16, 5) } },
    { id: 'n-trail', type: 'line', source: 'osm', 'source-layer': 'transportation', minzoom: 10.5, filter: cls('path'), paint: { 'line-color': c.trail, 'line-opacity': z(10.5, 0, 11.5, .95), 'line-width': z(10.5, 1, 13, 1.9, 16, 2.8), 'line-dasharray': [3, 1.6] } },
    { id: 'n-border', type: 'line', source: 'osm', 'source-layer': 'boundary', filter: ['<=', ['coalesce', ['get', 'admin_level'], 99], 4], paint: { 'line-color': c.text, 'line-opacity': .35, 'line-width': 1, 'line-dasharray': [4, 3] } },
    label('trail-name', 'transportation_name', cls('path'), { minzoom: 11.5, size: z(11.5, 11, 14, 13, 16, 14), color: c.trail, font: ITALIC, halo: 2.2, layout: { 'symbol-placement': 'line', 'symbol-spacing': 320, 'text-padding': 4 } }),
    label('road-name', 'transportation_name', ['!', cls('path')], { minzoom: 13, size: 11, layout: { 'symbol-placement': 'line', 'symbol-spacing': 350 } }),
    label('water', 'water_name', null, { minzoom: 9, size: z(9, 11, 14, 13), color: c.water, font: ITALIC }),
    label('stream', 'waterway', ['has', 'name'], { minzoom: 12.5, size: z(12.5, 11, 15, 12), color: c.water, font: ITALIC, layout: { 'symbol-placement': 'line' } }),
    label('peak', 'mountain_peak', ['has', 'name'], { minzoom: 10.5, size: z(10.5, 11, 14, 13), font: BOLD, halo: 1.8,
      field: ['format', '▲\n', { 'font-scale': .75 }, name, {}, '\n', {}, ['case', ['has', 'ele'], ['concat', ['number-format', ['coalesce', ['get', feet ? 'ele_ft' : 'ele'], 0], {}], feet ? ' ft' : ' m'], ''], { 'font-scale': .82, 'text-font': ['literal', FONT] }],
      layout: { 'symbol-sort-key': ['get', 'rank'], 'text-padding': 6, 'text-line-height': 1.1 } }),
    label('hamlet', 'place', cls('village', 'hamlet', 'suburb', 'neighbourhood'), { minzoom: 10, size: z(10, 11, 14, 13) }),
    label('town', 'place', cls('town'), { minzoom: 7.5, size: z(7, 11, 12, 15), font: BOLD }),
    label('city', 'place', cls('city'), { size: z(5, 12, 12, 19), font: BOLD }),
    label('state', 'place', cls('state', 'country'), { maxzoom: 7, size: 13, paint: { 'text-opacity': .7 } }),
  ];
}

/** A complete MapLibre style. o: {feet, dark, names, roads, contours, photo: a PHOTOS year on the Winter map, or nothing}. */
export function style(base, o) {
  let c = LOOK[base === 'topo' && o.dark ? 'dark' : base];
  const d = o.dark;
  if (base === 'winter' && PHOTOS[o.photo]) {   // over the black-and-white photos (zoom 12 on): white names with a dark edge, light trails
    const on = (far, near) => ['step', ['zoom'], far, 12, near];
    c = { ...c, text: on(c.text, '#ffffff'), halo: on(c.halo, 'rgba(12,14,18,.85)'), trail: on(c.trail, '#eef1f4'), trailEdge: on(c.trailEdge, 'rgba(0,0,0,.55)') };
  }
  const thresholds = o.feet ? { 11: [200, 1000], 13: [100, 500], 14: [40, 200], 16: [20, 100] } : { 11: [50, 250], 13: [20, 100], 15: [10, 50] };
  const s = {
    version: 8,
    glyphs: 'https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf',
    sources: {
      osm: { type: 'vector', url: 'https://tiles.openfreemap.org/planet', attribution: `<a href="https://openfreemap.org">OpenFreeMap</a> ${OSM}` },
      contours: { type: 'vector', maxzoom: 15, tiles: [dem.contourProtocolUrl({ multiplier: o.feet ? 3.28084 : 1, thresholds, contourLayer: 'contours', elevationKey: 'ele', levelKey: 'level', overzoom: 1 })] },
    },
    layers: [],
  };
  if (base === 'winter' || base === 'mono') {   // mono: the same winter pictures (snow model + leaf-off photos, stitched on the server), black and white
    const mono = base === 'mono';
    s.sources.base = { type: 'raster', tiles: [new URL('api/winter/', document.baseURI).href + '{z}/{x}/{y}.jpg'], tileSize: 256, minzoom: 5, maxzoom: 18,   // 512 px pictures drawn at 256: sharp on every screen
      bounds: AREA,
      attribution: 'Winter: contains modified Copernicus Sentinel data 2025 · VCGI leaf-off photos 2011–2015 · NH GRANIT 2015' };
    s.sources.beyond = { type: 'raster', tiles: WORLD.tiles, tileSize: 256, maxzoom: WORLD.maxzoom, attribution: `Outside VT and NH: ${WORLD.credit}` };
    s.layers.push({ id: 'bg', type: 'background', paint: { 'background-color': '#dfe6ec' } },
      { id: 'beyond', type: 'raster', source: 'beyond', paint: { 'raster-saturation': -.9, 'raster-brightness-min': .35, 'raster-contrast': -.1 } },
      { id: 'base', type: 'raster', source: 'base', paint: { 'raster-fade-duration': 150, ...(mono ? { 'raster-saturation': -1, 'raster-brightness-min': .14, 'raster-brightness-max': 1 } : { 'raster-contrast': .3, 'raster-brightness-max': .8 }) } });   // darker woods, bright snow: contrast like Strava's (Davis, 31 Dec)
    if (!mono && PHOTOS[o.photo]) {   // not on mono: those photos cover only part of the state (a seam where they end) and their spruce goes black (Davis, 31 Dec). Vermont's spring photos, leaves off: single trees show. Black and white, so they read like snow
      s.sources.photo = { type: 'raster', tiles: [`${VCGI}/IMG_VCGI_CLR${o.photo}_WM_CACHE/ImageServer/tile/{z}/{y}/{x}`], tileSize: 256, minzoom: 11, maxzoom: PHOTOS[o.photo][1],
        bounds: [-73.44, 42.72, -71.46, 45.02], attribution: `Leaf-off photos ${o.photo}: VCGI` };
      s.layers.push({ id: 'photo', type: 'raster', source: 'photo', minzoom: 11, paint: { 'raster-saturation': -1, 'raster-contrast': mono ? .3 : .45, 'raster-brightness-min': .03, 'raster-brightness-max': mono ? .88 : .76, 'raster-opacity': ['interpolate', ['linear'], ['zoom'], 11, 0, 12, 1], 'raster-fade-duration': 120 } });
    }
  } else if (base === 'satellite') {
    const look = { 'raster-saturation': -.28, 'raster-brightness-max': .9 };
    s.sources.base = { type: 'raster', tiles: WORLD.tiles, tileSize: 256, maxzoom: WORLD.maxzoom, attribution: `Imagery ${WORLD.credit}` };
    s.layers.push({ id: 'base', type: 'raster', source: 'base', paint: look });   // calmer, so tracks stand out
    if (PUBLIC) {
      s.sources.close = { type: 'raster', tiles: [`${VCGI}/IMG_VCGI_CLR2023_WM_CACHE/ImageServer/tile/{z}/{y}/{x}`], tileSize: 256, minzoom: 16, maxzoom: PHOTOS[2023][1], bounds: [-73.44, 42.72, -71.46, 45.02], attribution: 'Close up: VCGI 2023' };
      s.layers.push({ id: 'close', type: 'raster', source: 'close', minzoom: 16, paint: { ...look, 'raster-opacity': ['interpolate', ['linear'], ['zoom'], 16, 0, 16.6, 1] } });
    }
  } else {
    s.sources.relief = { type: 'raster-dem', encoding: 'terrarium', tileSize: 256, maxzoom: 14, tiles: [DEM], attribution: 'Terrain: <a href="https://registry.opendata.aws/terrain-tiles/">AWS Terrain Tiles</a>' };
    const fill = (id, layer, filter, color, opacity = 1) => ({ id, type: 'fill', source: 'osm', 'source-layer': layer, ...(filter && { filter }), paint: { 'fill-color': color, 'fill-opacity': opacity } });
    s.layers.push({ id: 'bg', type: 'background', paint: { 'background-color': d ? '#26272c' : '#f4f6f5' } },
      fill('b-wood', 'landcover', cls('wood'), d ? '#2a302e' : '#dfe9e0'),
      fill('b-grass', 'landcover', cls('grass', 'farmland'), d ? '#2b2c2f' : '#f1f3ea', .7),
      fill('b-rock', 'landcover', cls('rock', 'sand'), d ? '#3a3a3d' : '#e6e4e0'),
      fill('b-ice', 'landcover', cls('ice'), d ? '#4b5560' : '#ffffff'),
      fill('b-town', 'landuse', cls('residential', 'commercial', 'industrial'), d ? '#2f3035' : '#eceef0', .7),
      { id: 'b-relief', type: 'hillshade', source: 'relief', paint: { 'hillshade-exaggeration': z(8, .55, 13, .38), 'hillshade-shadow-color': d ? '#000000' : '#5c6b78', 'hillshade-highlight-color': d ? '#6a6d75' : '#ffffff', 'hillshade-accent-color': d ? '#111214' : '#8a97a3', 'hillshade-illumination-direction': 315 } },
      fill('b-water', 'water', null, d ? '#1b2a38' : '#bcd3e3'),
      { ...fill('b-building', 'building', null, d ? '#3a3c42' : '#d8dde1'), minzoom: 14 });
  }
  if (c.shade) {   // soft relief shading over the pictures: in 2D the ridges stand up out of the map
    s.sources.relief = { type: 'raster-dem', encoding: 'terrarium', tileSize: 256, maxzoom: 14, tiles: [DEM], attribution: 'Terrain: <a href="https://registry.opendata.aws/terrain-tiles/">AWS Terrain Tiles</a>' };
    // winter: deep shading that stays over the photos (their spring shadows are faint) and only thins out past zoom 14, where the
    // coarse terrain tiles would band; dark shadows and almost no white wash, so ridges and valleys stand out like on Strava's map
    // mono (like Strava's 2D): sunlit slopes brightened as much as shaded ones are darkened, so it reads light, not murky (Davis, 31 Dec)
    const winter = base === 'winter', mono = base === 'mono';
    const ex = winter ? z(8, .8, 12, .6, 14, .4, 15.5, .15) : mono ? z(8, .65, 12, .5, 14, .35, 15.5, .15) : z(8, c.shade + .15, 13, c.shade);
    const [shadow, light, accent] = winter ? ['rgba(0,0,0,.85)', 'rgba(255,255,255,.08)', 'rgba(0,0,0,.45)'] : mono ? ['rgba(0,0,0,.42)', 'rgba(255,255,255,.4)', 'rgba(0,0,0,.15)'] : ['rgba(0,0,0,.55)', 'rgba(255,255,255,.35)', 'rgba(0,0,0,.25)'];
    s.layers.push({ id: 'b-relief', type: 'hillshade', source: 'relief', paint: { 'hillshade-exaggeration': ex, 'hillshade-shadow-color': shadow,
      'hillshade-highlight-color': light, 'hillshade-accent-color': accent, 'hillshade-illumination-direction': 315, 'hillshade-illumination-anchor': 'map' } });
  }
  const hide = on => l => (on ? l : { ...l, layout: { ...l.layout, visibility: 'none' } });
  const over = [...contours(c, o.feet).map(hide(o.contours)), ...names(c, o.feet).map(l => l.id.startsWith('w-') ? l : hide(l.id.startsWith('r-') || l.id === 'n-road-name' ? o.roads : o.names)(l))];
  s.layers.push(...over.filter(l => l.type !== 'symbol'), ...over.filter(l => l.type === 'symbol'));   // app.js puts the tracks between the two
  return s;
}
