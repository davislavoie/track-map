// The public map only: what to know before trusting it (shown on the first visit), where the data comes from, and how to reach us.
// ctx.about() opens it; ctx.about(line) opens it to report one line from the ski finder.
const SEEN = 'about-seen', VERSION = '1';   // raise VERSION to show it to everybody again
const ICON = '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 7.500h.01"/></svg>';

export function init(ctx) {
  if (ctx.MINE) return;
  const { esc } = ctx, { name = '', contact = '' } = document.documentElement.dataset;
  document.head.append(Object.assign(document.createElement('link'), { rel: 'stylesheet', href: 'features/about.css' }));
  const box = Object.assign(document.createElement('dialog'), { id: 'about', className: 'about' });
  box.setAttribute('aria-labelledby', 'about-title');
  document.body.append(box);

  const reach = line => {
    if (!/^(mailto:|https:)/.test(contact)) return '<b>There is no contact address yet.</b> This is a test version.';
    const about = line ? `${line.name} (${line.id})` : '';
    const url = contact.startsWith('mailto:') && about ? `${contact}${contact.includes('?') ? '&' : '?'}subject=${encodeURIComponent(`Ski line: ${about}`)}` : contact;
    return `<a href="${esc(url)}" target="_blank" rel="noopener">Contact us</a>${about ? ` and mention <b>${esc(about)}</b>` : ''}.`;
  };
  ctx.about = line => {
    box.innerHTML = `<div class="about-art" aria-hidden="true"></div><h2 id="about-title">${line ? 'Report a line' : 'Before you go'}</h2>
      ${line ? `<p>Is this line on your land, closed, unsafe or just wrong? ${reach(line)}</p><p>Landowners and land managers can ask for a line or a whole area to be taken off this map.</p>` : `
      <p><b>${esc(name)} is a beta for planning, not a guide.</b> A computer picked the ski lines from maps and lidar. Nobody has checked them on the ground.</p>
      <ul>
        <li><b>Avalanches happen in Vermont and New Hampshire.</b> A line without a warning is not a promise that it is safe. Read the <a href="https://www.mountwashingtonavalanchecenter.org" target="_blank" rel="noopener">avalanche forecast</a> where there is one, and carry rescue gear you know how to use.</li>
        <li><b>The map can be wrong.</b> Expect cliffs, streams, thick brush, thin snow and hidden rocks that it does not show.</li>
        <li><b>Access changes.</b> Obey signs and closures, whatever the map says. Do not cut trees or brush.</li>
        <li><b>Snow and weather are estimates.</b> Look outside, go with others, and turn back when in doubt.</li>
      </ul>
      <details><summary>Where the data comes from</summary><p>Maps and trails: © <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors, OpenFreeMap. Terrain: USGS 3DEP, NRCan, AWS Terrain Tiles. Trees: Vermont lidar (VCGI), USDA Forest Service TreeMap, Meta and WRI canopy height, contains modified Copernicus Sentinel data 2025. Photos: USDA and USGS The National Map, VCGI, NH GRANIT. Rivers: USGS. Swimming holes: Vermont River Conservancy. Foliage dates: Vermont Department of Forests, Parks and Recreation. Snow and weather: NOAA, <a href="https://open-meteo.com" target="_blank" rel="noopener">Open-Meteo</a>. Other sources are named on each card and in the corner of the map.</p></details>
      <details><summary>Your land, a mistake, or a question</summary><p>${reach()} Landowners and land managers can ask for a line or a whole area to be taken off this map.</p></details>
      <details><summary>Privacy</summary><p>No accounts and no tracking cookies. Your settings stay in this browser. Map pictures come partly from other services (OpenFreeMap, USGS, VCGI, AWS), which see your internet address as any website does.</p></details>`}
      <button type="button" class="action primary" autofocus>${line ? 'Close' : 'I understand'}</button>`;
    box.querySelector('.action').onclick = () => box.close();
    if (!box.open) box.showModal();
    box.scrollTop = 0;
  };
  box.addEventListener('close', () => { if (box.querySelector('h2').textContent === 'Before you go') localStorage.setItem(SEEN, VERSION); });
  ctx.addPill({ id: 'about', label: 'About', icon: ICON, onClick: () => ctx.about() });
  if (localStorage.getItem(SEEN) !== VERSION) ctx.about();
}
