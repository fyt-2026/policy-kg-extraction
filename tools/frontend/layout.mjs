// Build-time layout for the global map: ForceAtlas2 (Barnes-Hut) + noverlap, seeded so reruns are identical.
// in : data/graph/map_input.json (from pipeline/s09_graphmap.py)
// out: data/graph/map.json  (nodes with x, y, size; edges; communities with label anchors)
import { readFileSync, writeFileSync } from 'node:fs';
import Graph from 'graphology';
import forceAtlas2 from 'graphology-layout-forceatlas2';
import noverlap from 'graphology-layout-noverlap';

const root = new URL('../../', import.meta.url);
const inp = JSON.parse(readFileSync(new URL('data/graph/map_input.json', root), 'utf8'));

// mulberry32: deterministic start positions (seeded per community so clusters start apart)
function rng(seed) { return () => { seed |= 0; seed = (seed + 0x6D2B79F5) | 0; let t = Math.imul(seed ^ (seed >>> 15), 1 | seed); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; }
const rand = rng(20261203);
const g = new Graph({ type: 'undirected', multi: false });
const nc = Math.max(1, inp.communities.length);
for (const n of inp.nodes) {
  const ang = n.c >= 0 ? (n.c / nc) * Math.PI * 2 : rand() * Math.PI * 2;
  const r = n.c >= 0 ? 60 + rand() * 30 : 100 + rand() * 40;
  g.addNode(n.id, { x: Math.cos(ang) * r + rand() * 10, y: Math.sin(ang) * r + rand() * 10, size: 1 });
}
// 只影响布局（不改社区、不改显示的线）：同一社区内的线拉得更紧，跨社区的线放松，社区之间才会分开
const comOf = Object.fromEntries(inp.nodes.map((n) => [n.id, n.c]));
const INTRA = 3, INTER = 0.25;
for (const e of inp.edges) {
  const same = comOf[e.s] >= 0 && comOf[e.s] === comOf[e.t];
  const w = e.w * (same ? INTRA : INTER);
  if (g.hasEdge(e.s, e.t)) g.updateEdgeAttribute(e.s, e.t, 'weight', (x) => x + w);
  else g.addEdge(e.s, e.t, { weight: w });
}
const t0 = Date.now();
// strongGravityMode 把只连一两条线的边缘点拉回来（否则它们飘到很远）；重力很低、scalingRatio 高，让社区之间留出空隙
const settings = { ...forceAtlas2.inferSettings(g), barnesHutOptimize: true, barnesHutTheta: 0.6, gravity: 0.02,
  scalingRatio: 30, strongGravityMode: true, linLogMode: true, outboundAttractionDistribution: true, edgeWeightInfluence: 1, slowDown: 2 };
forceAtlas2.assign(g, { iterations: 900, settings, getEdgeWeight: 'weight' });

// 社区"拉开"：每个社区整体沿"全图中心 -> 社区重心"方向外移 EXPLODE 倍的距离，社区之间留出空白；
// 社区内部的相对位置不变，小社区（c=-1）的点不动
const EXPLODE = 0.7;
{
  let gx = 0, gy = 0;
  g.forEachNode((n, a) => { gx += a.x; gy += a.y; });
  gx /= g.order; gy /= g.order;
  const cen = {};
  for (const n of inp.nodes) {
    if (n.c < 0) continue;
    const a = g.getNodeAttributes(n.id);
    const c = (cen[n.c] = cen[n.c] || { x: 0, y: 0, k: 0 });
    c.x += a.x; c.y += a.y; c.k++;
  }
  for (const n of inp.nodes) {
    if (n.c < 0) continue;
    const c = cen[n.c];
    g.updateNodeAttributes(n.id, (a) => ({ ...a, x: a.x + EXPLODE * (c.x / c.k - gx), y: a.y + EXPLODE * (c.y / c.k - gy) }));
  }
}

// node size: sqrt(degree) mapped to 2..16 px (sigma units); used by noverlap too
const maxDeg = Math.max(...inp.nodes.map((n) => n.deg));
const size = (d) => 2 + 14 * Math.sqrt(d / maxDeg);
for (const n of inp.nodes) g.setNodeAttribute(n.id, 'size', size(n.deg));
noverlap.assign(g, { maxIterations: 120, settings: { margin: 1, ratio: 1.1, speed: 3 } });
const ms = Date.now() - t0;

const nodes = inp.nodes.map((n) => {
  const a = g.getNodeAttributes(n.id);
  return { ...n, x: +a.x.toFixed(2), y: +a.y.toFixed(2), size: +a.size.toFixed(2) };
});
// community label anchor = degree-weighted centroid
for (const c of inp.communities) {
  let sx = 0, sy = 0, sw = 0;
  for (const n of nodes) if (n.c === c.id) { const w = 1 + n.deg; sx += n.x * w; sy += n.y * w; sw += w; }
  c.x = +(sx / sw).toFixed(2); c.y = +(sy / sw).toFixed(2);
}
const out = { ...inp, nodes, layout: { algo: 'ForceAtlas2 (Barnes-Hut, linLog) + noverlap', iterations: 900, ms, settings } };
writeFileSync(new URL('data/graph/map.json', root), JSON.stringify(out));
console.log(`layout ${nodes.length} nodes / ${inp.edges.length} edges in ${ms} ms`);
