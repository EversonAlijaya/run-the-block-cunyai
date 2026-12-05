// Dark mode's map, in the style of Google Maps at night: navy ground, slate roads a little
// lighter than the ground, teal-green parks, near-black water, light labels.
//
// OpenStreetMap only serves its light, colourful tiles, and a CSS filter shifts every colour the
// same way (it can't make parks green AND water dark). So each tile's pixels are sorted by their
// colour into ground, building, road, park, water or label, and given that kind's dark colour.
// 32,768 colours are worked out once at load; each pixel is then a single table lookup, about
// a millisecond per tile.
(function () {
  const hex = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
  const COLOURS = {
    ground: hex("#1d2a44"),     // OSM's cream land
    building: hex("#26334f"),   // tan buildings and grey area outlines
    road: hex("#323f5d"),       // white streets
    major: hex("#3d4b6d"),      // yellow, orange, red and pink main roads
    label: hex("#d5dbe6"),      // dark text and icons
    park: hex("#264845"),       // light-green parks and grass
    wood: hex("#203f39"),       // darker-green woods and pitches
    parkLabel: hex("#8fcfa6"),  // dark-green park names
    water: hex("#0b1424"),      // light-blue water
    waterLabel: hex("#86a6dc"), // dark-blue water names
  };
  const mix = (a, b, t) => [0, 1, 2].map((i) => a[i] + (b[i] - a[i]) * t);
  const clamp = (t) => Math.max(0, Math.min(1, t));

  // Grey shades: white roads -> slate, cream ground -> navy, grey buildings -> a shade lighter,
  // dark text -> light. Labels' white halos turn slate, so light text stays readable.
  function neutral(L) {
    if (L >= 0.93) return mix(COLOURS.ground, COLOURS.road, clamp((L - 0.93) / 0.06));
    if (L >= 0.6) return mix(COLOURS.ground, COLOURS.building, clamp((0.93 - L) / 0.2));
    return mix(COLOURS.building, COLOURS.label, clamp((0.6 - L) / 0.45));
  }

  function convert(r, g, b) {
    r /= 255; g /= 255; b /= 255;
    const max = Math.max(r, g, b), min = Math.min(r, g, b);
    const chroma = max - min, L = (max + min) / 2;
    const base = neutral(L);
    if (chroma < 0.04) return base;
    let hue;
    if (max === r) hue = 60 * (((g - b) / chroma + 6) % 6);
    else if (max === g) hue = 60 * ((b - r) / chroma + 2);
    else hue = 60 * ((r - g) / chroma + 4);
    let target;
    if (hue >= 75 && hue < 168) {
      target = L < 0.45 ? COLOURS.parkLabel : L < 0.75 ? COLOURS.wood : COLOURS.park;
    } else if (hue >= 168 && hue < 250) {
      target = L < 0.55 ? COLOURS.waterLabel : COLOURS.water;
    } else if ((hue < 75 || hue >= 300) && chroma > 0.2 && L > 0.55) {
      target = COLOURS.major; // strongly coloured, light: main roads (pale pink shops stay ground)
    } else {
      return base;
    }
    // Blend by how colourful the pixel is, so the soft edges between areas stay smooth.
    return mix(base, target, clamp((chroma - 0.04) / 0.1));
  }

  const table = new Uint8ClampedArray(32768 * 3); // 5 bits per channel
  for (let i = 0; i < 32768; i++) {
    const c = convert(((i >> 10) & 31) * 8.226, ((i >> 5) & 31) * 8.226, (i & 31) * 8.226);
    table[i * 3] = c[0]; table[i * 3 + 1] = c[1]; table[i * 3 + 2] = c[2];
  }

  function darken(data) {
    for (let p = 0; p < data.length; p += 4) {
      const k = ((data[p] >> 3) << 10 | (data[p + 1] >> 3) << 5 | (data[p + 2] >> 3)) * 3;
      data[p] = table[k]; data[p + 1] = table[k + 1]; data[p + 2] = table[k + 2];
    }
  }

  // The old grey filter, used only if a browser won't let the page read the tile's pixels.
  const FALLBACK_FILTER = "grayscale(100%) invert(100%) brightness(0.9) contrast(0.85)";
  const isDark = () => document.documentElement.dataset.theme === "dark";

  // A tile layer that draws OSM tiles as they are in light mode, and recoloured in dark mode.
  // Call redraw() on it when the theme changes.
  window.RtbBasemap = L.TileLayer.extend({
    createTile(coords, done) {
      if (!isDark()) return L.TileLayer.prototype.createTile.call(this, coords, done);
      const size = this.getTileSize();
      const canvas = document.createElement("canvas");
      canvas.width = size.x;
      canvas.height = size.y;
      canvas.setAttribute("role", "presentation");
      const img = new Image();
      img.crossOrigin = "anonymous"; // OSM's tile servers allow it, so the pixels can be read
      img.onload = () => {
        const ctx = canvas.getContext("2d");
        ctx.drawImage(img, 0, 0, size.x, size.y);
        try {
          const pixels = ctx.getImageData(0, 0, size.x, size.y);
          darken(pixels.data);
          ctx.putImageData(pixels, 0, 0);
        } catch (_) {
          canvas.style.filter = FALLBACK_FILTER;
        }
        done(null, canvas);
      };
      img.onerror = (error) => done(error, canvas);
      img.src = this.getTileUrl(coords);
      return canvas;
    },
  });
})();
