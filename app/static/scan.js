/* global Html5Qrcode, Html5QrcodeSupportedFormats */
(function () {
  "use strict";

  var cfg = window.SCAN_CONFIG || {};
  var catalogUrl = cfg.catalogUrl || "catalog.json";
  var eanMapUrl = cfg.eanMapUrl || "ean.php";
  var offUrl = cfg.offUrl || null; // optional FastAPI proxy; else call OFF directly

  var state = {
    catalog: { products: [], offers: [] },
    eanMap: {},
    scanner: null,
    lastEan: null,
    locked: false,
  };

  var els = {
    reader: document.getElementById("reader"),
    status: document.getElementById("scan-status"),
    manual: document.getElementById("manual-ean"),
    manualBtn: document.getElementById("manual-ean-btn"),
    results: document.getElementById("scan-results"),
    confirm: document.getElementById("scan-confirm"),
  };

  function setStatus(msg, isErr) {
    if (!els.status) return;
    els.status.textContent = msg || "";
    els.status.classList.toggle("err", !!isErr);
  }

  function normalizeEan(value) {
    var digits = String(value || "").replace(/\D+/g, "");
    if (!digits) return "";
    if (digits.length > 13) digits = digits.slice(-13);
    while (digits.length > 8 && digits.charAt(0) === "0") digits = digits.slice(1);
    return digits;
  }

  function money(v) {
    if (v == null || v === "") return "—";
    var n = Number(v);
    if (isNaN(n)) return "—";
    return n.toFixed(2).replace(".", ",") + " €";
  }

  // OFF/Lidl noise that rarely appears on receipt lines.
  var QUERY_STOP = {
    milbona: 1, dulano: 1, kaese: 1, kase: 1, cheese: 1,
    jung: 1, classic: 1,
  };

  function tokenize(text) {
    return String(text || "")
      .toLowerCase()
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .replace(/[^a-z0-9]+/g, " ")
      .trim()
      .split(/\s+/)
      .filter(function (t) {
        return t.length >= 3;
      });
  }

  function tokenSetRatio(a, b) {
    var ta = tokenize(a);
    var tb = tokenize(b);
    if (!ta.length || !tb.length) return 0;
    var sa = {};
    var sb = {};
    ta.forEach(function (t) { sa[t] = true; });
    tb.forEach(function (t) { sb[t] = true; });
    var inter = 0;
    Object.keys(sa).forEach(function (t) { if (sb[t]) inter += 1; });
    var union = Object.keys(sa).length + Object.keys(sb).length - inter;
    if (!union) return 0;
    var cov = inter / Object.keys(sa).length;
    return Math.round(100 * (0.45 * (inter / union) + 0.55 * cov));
  }

  function coreQuery(text) {
    return tokenize(text)
      .filter(function (t) { return !QUERY_STOP[t]; })
      .join(" ");
  }

  function findProduct(artId) {
    return state.catalog.products.find(function (p) { return p.art_id === artId; }) || null;
  }

  /** Always top-3 history hits with score > 0 (no hard threshold). */
  function rankProducts(off) {
    var queries = [];
    var full = String((off && (off.query || off.name)) || "").trim();
    var nameOnly = String((off && off.name) || "").trim();
    var core = coreQuery(full);
    if (full) queries.push(full);
    if (nameOnly && nameOnly !== full) queries.push(nameOnly);
    if (core && core !== full && core !== nameOnly) queries.push(core);
    if (!queries.length) return [];

    return state.catalog.products
      .map(function (p) {
        var hay = (p.normalized_name || p.name || "") + " " + (p.name || "");
        var score = 0;
        queries.forEach(function (q) {
          score = Math.max(score, tokenSetRatio(q, hay));
        });
        return { product: p, score: score };
      })
      .filter(function (x) { return x.score > 0; })
      .sort(function (a, b) {
        if (b.score !== a.score) return b.score - a.score;
        return (b.product.buy_count || 0) - (a.product.buy_count || 0);
      })
      .slice(0, 3);
  }

  function offersForProduct(product) {
    var artId = String(product.art_id);
    var name = product.name || "";
    var exact = [];
    var fuzzy = [];
    state.catalog.offers.forEach(function (o) {
      var ids = o.product_ids || [];
      if (ids.indexOf(artId) !== -1) {
        exact.push({ offer: o, score: 100, kind: "exact" });
        return;
      }
      var title = ((o.brand || "") + " " + (o.title || "")).trim();
      var score = tokenSetRatio(name, title);
      if (score >= 55) {
        fuzzy.push({ offer: o, score: score, kind: "fuzzy" });
      }
    });
    exact.sort(function (a, b) {
      var pa = a.offer.offer_price;
      var pb = b.offer.offer_price;
      if (pa == null && pb == null) return 0;
      if (pa == null) return 1;
      if (pb == null) return -1;
      return pa - pb;
    });
    fuzzy.sort(function (a, b) { return b.score - a.score; });
    return exact.concat(fuzzy).slice(0, 8);
  }

  function alternativeOffers(product, primaryKeys) {
    var last = product.last_price;
    var name = product.name || "";
    var out = [];
    state.catalog.offers.forEach(function (o) {
      var key = o.source + ":" + o.external_id;
      if (primaryKeys[key]) return;
      var title = ((o.brand || "") + " " + (o.title || "")).trim();
      var score = tokenSetRatio(name, title);
      if (score < 55) return;
      if (o.offer_price != null) {
        if (last != null && Number(o.offer_price) >= Number(last)) return;
      }
      out.push({ offer: o, score: score, kind: "fuzzy" });
    });
    out.sort(function (a, b) {
      var pa = a.offer.offer_price;
      var pb = b.offer.offer_price;
      if (pa == null && pb == null) return b.score - a.score;
      if (pa == null) return 1;
      if (pb == null) return -1;
      return Number(pa) - Number(pb);
    });
    return out.slice(0, 5);
  }

  function escapeHtml(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function renderOfferRow(item) {
    var o = item.offer;
    var kind = item.kind === "exact" ? "Treffer" : "Alternative";
    var price = o.offer_price != null ? money(o.offer_price) : "";
    var list = o.list_price != null ? "<s class=\"list-price\">" + money(o.list_price) + "</s>" : "";
    var link = o.url
      ? "<a class=\"offer-link\" href=\"" + escapeHtml(o.url) + "\" target=\"_blank\" rel=\"noopener noreferrer\">" +
        escapeHtml(o.title) + "</a>"
      : escapeHtml(o.title);
    return (
      "<article class=\"scan-offer kind-" + (item.kind === "exact" ? "exact" : "fuzzy") + "\">" +
      (o.image ? "<img class=\"thumb\" src=\"" + escapeHtml(o.image) + "\" alt=\"\" loading=\"lazy\">" : "") +
      "<div class=\"body\">" +
      "<p class=\"offer-line\">" + link +
      " <span class=\"score-pill\"><span class=\"kind\">" + kind + "</span></span></p>" +
      "<p class=\"price-line\">" +
      (price ? "<span class=\"offer-price\">" + price + "</span> " : "") +
      list +
      "</p>" +
      "<p class=\"sync-stamp\">" + escapeHtml(o.source) +
      (item.score ? " · Score " + item.score : "") +
      (!price ? " · Preis in App" : "") +
      "</p></div></article>"
    );
  }

  function showProductResult(product, meta) {
    var matches = offersForProduct(product);
    var primaryKeys = {};
    matches.forEach(function (m) {
      primaryKeys[m.offer.source + ":" + m.offer.external_id] = true;
    });
    var alts = alternativeOffers(product, primaryKeys);
    // Prefer showing fuzzy-cheaper as alternatives section if not already in matches
    var html = "";
    html += "<section class=\"panel\">";
    html += "<h2>" + escapeHtml(product.name) + "</h2>";
    if (meta && meta.offQuery) {
      html += "<p class=\"sync-stamp\">OFF: " + escapeHtml(meta.offQuery) + " · EAN " + escapeHtml(meta.ean || "") + "</p>";
    } else if (meta && meta.ean) {
      html += "<p class=\"sync-stamp\">EAN " + escapeHtml(meta.ean) + " (gespeichert)</p>";
    }
    html += "<table class=\"buy-stats\"><thead><tr><th>×</th><th>Zuletzt</th><th>Letzter €</th><th>Min €</th></tr></thead><tbody><tr>";
    html += "<td>" + (product.buy_count || 0) + "</td>";
    html += "<td>" + escapeHtml((product.last_bought || "").slice(0, 10)) + "</td>";
    html += "<td>" + money(product.last_price).replace(" €", "") + "</td>";
    html += "<td>" + money(product.min_price).replace(" €", "") + "</td>";
    html += "</tr></tbody></table></section>";

    html += "<section class=\"panel\"><h2>Angebote</h2>";
    if (!matches.length) {
      html += "<p class=\"muted\">Kein aktuelles Angebot für dieses Produkt.</p>";
    } else {
      html += "<div class=\"match-list\">" + matches.map(renderOfferRow).join("") + "</div>";
    }
    html += "</section>";

    if (alts.length) {
      html += "<section class=\"panel\"><h2>Günstigere Alternativen</h2>";
      html += "<div class=\"match-list\">" + alts.map(renderOfferRow).join("") + "</div></section>";
    }

    els.results.innerHTML = html;
    els.confirm.hidden = true;
    els.confirm.innerHTML = "";
    state.locked = false;
  }

  function showConfirm(ean, off, candidates) {
    var html = "<section class=\"panel\">";
    html += "<h2>Welches Produkt?</h2>";
    html += "<p class=\"sync-stamp\">EAN " + escapeHtml(ean);
    if (off && off.query) html += " · OFF: " + escapeHtml(off.query);
    html += "</p><div class=\"confirm-list\">";
    candidates.forEach(function (c, idx) {
      html +=
        "<button type=\"button\" class=\"confirm-item\" data-idx=\"" + idx + "\">" +
        "<strong>" + escapeHtml(c.product.name) + "</strong>" +
        "<span class=\"sync-stamp\">Score " + c.score + " · ×" + (c.product.buy_count || 0) +
        (c.product.last_price != null ? " · zuletzt " + money(c.product.last_price) : "") +
        "</span></button>";
    });
    html += "<button type=\"button\" class=\"confirm-item ghost\" data-idx=\"-1\">Keins davon</button>";
    html += "</div></section>";
    els.confirm.hidden = false;
    els.confirm.innerHTML = html;
    els.results.innerHTML = "";
    els.confirm.querySelectorAll("button.confirm-item").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var idx = Number(btn.getAttribute("data-idx"));
        if (idx < 0) {
          els.confirm.hidden = true;
          setStatus("Nicht zugeordnet.", false);
          state.locked = false;
          return;
        }
        var chosen = candidates[idx].product;
        persistEan(ean, chosen.art_id).then(function () {
          showProductResult(chosen, { ean: ean, offQuery: off && off.query });
          setStatus("Gespeichert: " + chosen.name, false);
        });
      });
    });
  }

  function lookupOff(ean) {
    if (offUrl) {
      return fetch(offUrl + encodeURIComponent(ean), { credentials: "same-origin" })
        .then(function (r) { return r.json(); });
    }
    var url =
      "https://world.openfoodfacts.org/api/v2/product/" +
      encodeURIComponent(ean) +
      "?fields=code,product_name,product_name_de,brands,quantity";
    return fetch(url)
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (!data || data.status !== 1) return { ok: false, ean: ean, error: "not found" };
        var p = data.product || {};
        var name = (p.product_name_de || p.product_name || "").trim();
        var brand = String(p.brands || "").split(",")[0].trim();
        if (!name && !brand) return { ok: false, ean: ean, error: "empty product" };
        return {
          ok: true,
          ean: String(p.code || ean),
          name: name,
          brand: brand,
          query: [brand, name].filter(Boolean).join(" "),
        };
      });
  }

  function persistEan(ean, artId) {
    state.eanMap[ean] = artId;
    return fetch(eanMapUrl, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify({ ean: ean, art_id: artId, action: "add" }),
    })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (data && data.map) state.eanMap = data.map;
      })
      .catch(function () {
        /* local file:// or missing PHP — map stays in memory for session */
      });
  }

  function handleEan(raw) {
    var ean = normalizeEan(raw);
    if (ean.length < 8) {
      setStatus("Ungültiger Code.", true);
      return;
    }
    if (state.locked && state.lastEan === ean) return;
    state.locked = true;
    state.lastEan = ean;
    setStatus("EAN " + ean + " …", false);

    var mapped = state.eanMap[ean];
    if (mapped) {
      var product = findProduct(mapped);
      if (product) {
        showProductResult(product, { ean: ean });
        setStatus("Bekannter Code → " + product.name, false);
        return;
      }
    }

    lookupOff(ean)
      .then(function (off) {
        if (!off || !off.ok) {
          setStatus("Nicht in Open Food Facts: " + ean, true);
          state.locked = false;
          return;
        }
        var candidates = rankProducts(off);
        if (!candidates.length) {
          setStatus("Kein passendes Produkt in deiner Historie für „" + (off.query || "") + "“.", true);
          state.locked = false;
          return;
        }
        // Always Top-3 Confirm — learn mapping explicitly (OFF names ≠ receipt names).
        showConfirm(ean, off, candidates);
        setStatus("Bitte Produkt bestätigen (Top " + candidates.length + ").", false);
      })
      .catch(function (err) {
        setStatus("Lookup fehlgeschlagen: " + (err && err.message ? err.message : err), true);
        state.locked = false;
      });
  }

  function startScanner() {
    if (!els.reader || typeof Html5Qrcode === "undefined") {
      setStatus("Scanner-Bibliothek nicht geladen — EAN unten eintippen.", true);
      return;
    }
    // Retail: EAN/UPC + Code128/39/ITF (Import/Non-Food oft nicht EAN).
    var formats = [
      Html5QrcodeSupportedFormats.EAN_13,
      Html5QrcodeSupportedFormats.EAN_8,
      Html5QrcodeSupportedFormats.UPC_A,
      Html5QrcodeSupportedFormats.UPC_E,
      Html5QrcodeSupportedFormats.CODE_128,
      Html5QrcodeSupportedFormats.CODE_39,
      Html5QrcodeSupportedFormats.ITF,
    ];
    state.scanner = new Html5Qrcode("reader", { formatsToSupport: formats, verbose: false });
    state.scanner
      .start(
        { facingMode: "environment" },
        {
          fps: 10,
          // Wide strip: EAN-13 is horizontal; tiny height is OK, width matters.
          qrbox: function (viewW, viewH) {
            var w = Math.min(viewW, Math.floor(viewW * 0.92));
            var h = Math.min(110, Math.floor(viewH * 0.55));
            return { width: Math.max(200, w), height: Math.max(72, h) };
          },
        },
        function (decoded) { handleEan(decoded); },
        function () {}
      )
      .then(function () { setStatus("Kamera aktiv — Barcode vorhalten.", false); })
      .catch(function (err) {
        setStatus("Kamera nicht verfügbar (" + err + "). EAN unten eingeben.", true);
      });
  }

  function loadJson(url) {
    return fetch(url, { credentials: "same-origin", cache: "no-store" }).then(function (r) {
      if (!r.ok) throw new Error(url + " " + r.status);
      return r.json();
    });
  }

  Promise.all([
    loadJson(catalogUrl),
    loadJson(eanMapUrl).catch(function () { return { map: {} }; }),
  ])
    .then(function (pair) {
      state.catalog = pair[0] || { products: [], offers: [] };
      state.eanMap = (pair[1] && pair[1].map) || {};
      setStatus(
        state.catalog.products.length +
          " Produkte · " +
          state.catalog.offers.length +
          " Angebote · " +
          Object.keys(state.eanMap).length +
          " gespeicherte EANs",
        false
      );
      startScanner();
    })
    .catch(function (err) {
      setStatus("Catalog laden fehlgeschlagen: " + err, true);
    });

  if (els.manualBtn && els.manual) {
    els.manualBtn.addEventListener("click", function () {
      handleEan(els.manual.value);
    });
    els.manual.addEventListener("keydown", function (ev) {
      if (ev.key === "Enter") handleEan(els.manual.value);
    });
  }
})();
