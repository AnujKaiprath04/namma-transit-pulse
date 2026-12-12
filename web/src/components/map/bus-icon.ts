/**
 * Icon atlas for buses: a rounded bus body with a pointed nose (so heading is readable at a
 * glance) and a slightly larger halo drawn underneath for contrast on any basemap.
 * Both are masks: deck.gl tints them with the delay colour.
 */

const BUS = `<path d="M24 6 L36 16 V52 a6 6 0 0 1 -6 6 H18 a6 6 0 0 1 -6 -6 V16 Z" fill="#fff"/>`;
const HALO = `<path d="M24 1 L41 14 V52 a11 11 0 0 1 -11 11 H18 a11 11 0 0 1 -11 -11 V14 Z" fill="#fff"/>`;

const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="96" height="64" viewBox="0 0 96 64">${BUS}<g transform="translate(48 0)">${HALO}</g></svg>`;

export const BUS_ATLAS = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;

export const BUS_MAPPING = {
  bus: { x: 0, y: 0, width: 48, height: 64, mask: true },
  halo: { x: 48, y: 0, width: 48, height: 64, mask: true },
} as const;
