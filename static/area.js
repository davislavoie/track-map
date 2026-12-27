// The area the maps cover: west, south, east, north. The same numbers as app/area.py.
export const AREA = [-73.5, 42.72, -71, 45.02];
export const inArea = (lng, lat) => lng >= AREA[0] && lng <= AREA[2] && lat >= AREA[1] && lat <= AREA[3];
