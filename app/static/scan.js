/* global Html5Qrcode, Html5QrcodeSupportedFormats */
(function () {
  "use strict";

  var cfg = window.SCAN_CONFIG || {};
  var catalogUrl = cfg.catalogUrl || "catalog.json";
  var eanMapUrl = cfg.eanMapUrl || "ean.php";
  var offUrl = cfg.offUrl || null;
  var autoStart = cfg.autoStart !== false;
  var modalMode = cfg.mode === "modal" || !!document.getElementById("scan-modal");

  var state = {
    catalog: { products: [], offers: [] },
    eanMap: {},
    scanner: null,
    lastEan: null,
    locked: false,
    dataReady: null,
  };

  var els = {
    modal: document.getElementById("scan-modal"),
    reader: document.getElementById("reader"),
    status: document.getElementById("scan-status"),
    manual: document.getElementById("manual-ean"),
    manualBtn: document.getElementById("manual-ean-btn"),
    results: document.getElementById("scan-results"),
    confirm: document.getElementById("scan-confirm"),
    openBtn: document.getElementById("scan-open"),
    closeBtn: document.getElementById("scan-close"),
    againBtn: document.getElementById("scan-again"),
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

  var QUERY_STOP = {
    milbona: 1, dulano: 1, kaese: 1, kase: 1, cheese: 1,
    jung: 1, classic: 1,
  };
  // Alone too weak for Top-3 (Bon oft nur „… Kräuter“).
  var WEAK_TOKENS = {
    krauter: 1, feine: 1, sahnige: 1, natur: 1, light: 1,
    bio: 1, frisch: 1, cream: 1,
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

  function buildProductQueries(off, extraName) {
    var queries = [];
    function add(q) {
      q = String(q || "").trim();
      if (!q) return;
      if (queries.indexOf(q) === -1) queries.push(q);
      var core = coreQuery(q);
      if (core && queries.indexOf(core) === -1) queries.push(core);
    }
    var full = String((off && (off.query || off.name)) || "").trim();
    var nameOnly = String((off && off.name) || "").trim();
    add(full);
    add(nameOnly);
    add(extraName);
    return queries;
  }

  function scoreProductAgainstQueries(product, queries) {
    var hay = (product.normalized_name || product.name || "") + " " + (product.name || "");
    var score = 0;
    queries.forEach(function (q) {
      score = Math.max(score, tokenSetRatio(q, hay));
    });
    return score;
  }

  function priceAsc(a, b) {
    var pa = a == null ? null : Number(a);
    var pb = b == null ? null : Number(b);
    if (pa == null && pb == null) return 0;
    if (pa == null) return 1;
    if (pb == null) return -1;
    return pa - pb;
  }

  function distinctiveTokens(text) {
    return tokenize(text).filter(function (t) {
      return !QUERY_STOP[t] && !WEAK_TOKENS[t];
    });
  }

  function hasDistinctiveOverlap(queryText, product) {
    var keys = distinctiveTokens(queryText);
    if (!keys.length) return true; // only weak tokens → fall back to score
    var hay = tokenize((product.normalized_name || "") + " " + (product.name || ""));
    var set = {};
    hay.forEach(function (t) { set[t] = true; });
    return keys.some(function (t) { return set[t]; });
  }

  function rankProducts(off) {
    var queries = buildProductQueries(off, null);
    if (!queries.length) return [];
    var probe = String((off && (off.query || off.name)) || "");

    return state.catalog.products
      .map(function (p) {
        return { product: p, score: scoreProductAgainstQueries(p, queries) };
      })
      .filter(function (x) {
        return x.score >= 50 && hasDistinctiveOverlap(probe, x.product);
      })
      .sort(function (a, b) {
        if (b.score !== a.score) return b.score - a.score;
        return (b.product.buy_count || 0) - (a.product.buy_count || 0);
      })
      .slice(0, 3);
  }

  /** Other bought products in the same “family” (e.g. other milks), cheapest last-price first. */
  function relatedHistoryProducts(product, offQuery, limit) {
    var queries = buildProductQueries(
      offQuery ? { query: offQuery } : null,
      product && product.name
    );
    if (!queries.length) return [];
    var exclude = product ? String(product.art_id) : "";
    return state.catalog.products
      .filter(function (p) { return String(p.art_id) !== exclude; })
      .map(function (p) {
        return { product: p, score: scoreProductAgainstQueries(p, queries) };
      })
      .filter(function (x) { return x.score >= 55; })
      .sort(function (a, b) {
        var byPrice = priceAsc(a.product.last_price, b.product.last_price);
        if (byPrice !== 0) return byPrice;
        if (b.score !== a.score) return b.score - a.score;
        return (b.product.buy_count || 0) - (a.product.buy_count || 0);
      })
      .slice(0, limit || 4);
  }

  function offerQueries(product, offQuery) {
    var qs = [];
    function add(q) {
      q = String(q || "").trim();
      if (!q) return;
      if (qs.indexOf(q) === -1) qs.push(q);
      var core = coreQuery(q);
      if (core && qs.indexOf(core) === -1) qs.push(core);
    }
    if (product) add(product.name);
    add(offQuery);
    return qs;
  }

  /**
   * Current coupon/leaflet hits for scanned product + OFF name (e.g. all "Gouda" deals).
   * Exact = offer.product_ids contains chosen art_id.
   */
  function offersForScan(product, offQuery) {
    var artId = product ? String(product.art_id) : "";
    var queries = offerQueries(product, offQuery);
    if (!queries.length) return [];
    var out = [];
    state.catalog.offers.forEach(function (o) {
      var ids = o.product_ids || [];
      var title = ((o.brand || "") + " " + (o.title || "")).trim();
      var score = 0;
      var exact = artId && ids.indexOf(artId) !== -1;
      if (exact) {
        score = 100;
      } else {
        queries.forEach(function (q) {
          score = Math.max(score, tokenSetRatio(q, title));
        });
      }
      if (!exact && score < 55) return;
      out.push({ offer: o, score: score, kind: exact ? "exact" : "fuzzy" });
    });
    out.sort(function (a, b) {
      // Price ascending first; exact ties before fuzzy; then score.
      var byPrice = priceAsc(a.offer.offer_price, b.offer.offer_price);
      if (byPrice !== 0) return byPrice;
      if (a.kind !== b.kind) return a.kind === "exact" ? -1 : 1;
      return b.score - a.score;
    });
    return out.slice(0, 12);
  }

  function renderProductBlock(product, heading, offQuery) {
    var html = "<section class=\"panel scan-result-panel\">";
    html += "<h2>" + escapeHtml(heading || product.name) + "</h2>";
    html += "<p class=\"sync-stamp\">" + escapeHtml(product.name) + "</p>";
    html += "<table class=\"buy-stats\"><thead><tr><th>×</th><th>Zuletzt</th><th>Letzter €</th><th>Min €</th></tr></thead><tbody><tr>";
    html += "<td>" + (product.buy_count || 0) + "</td>";
    html += "<td>" + escapeHtml((product.last_bought || "").slice(0, 10)) + "</td>";
    html += "<td>" + money(product.last_price).replace(" €", "") + "</td>";
    html += "<td>" + money(product.min_price).replace(" €", "") + "</td>";
    html += "</tr></tbody></table>";
    var offers = offersForScan(product, offQuery);
    if (!offers.length) {
      html += "<p class=\"muted\">Kein aktuelles Angebot.</p>";
    } else {
      html += "<div class=\"match-list\">" + offers.map(renderOfferRow).join("") + "</div>";
    }
    return html + "</section>";
  }

  function renderOffersSection(title, items, emptyMsg) {
    var html = "<section class=\"panel scan-result-panel\"><h2>" + escapeHtml(title) + "</h2>";
    if (!items.length) {
      html += "<p class=\"muted\">" + escapeHtml(emptyMsg) + "</p>";
    } else {
      html += "<div class=\"match-list\">" + items.map(renderOfferRow).join("") + "</div>";
    }
    return html + "</section>";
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
    // product_ids hit OR strong fuzzy → Treffer (coupon often has empty product_ids).
    var kind = item.kind === "exact" || item.score >= 80 ? "Treffer" : "Alternative";
    var price = o.offer_price != null ? money(o.offer_price) : "";
    var list = o.list_price != null ? "<s class=\"list-price\">" + money(o.list_price) + "</s>" : "";
    var link = o.url
      ? "<a class=\"offer-link\" href=\"" + escapeHtml(o.url) + "\" target=\"_blank\" rel=\"noopener noreferrer\">" +
        escapeHtml(o.title) + "</a>"
      : escapeHtml(o.title);
    return (
      "<article class=\"scan-offer kind-" + (kind === "Treffer" ? "exact" : "fuzzy") + "\">" +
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

  function finishIdle(statusMsg, isErr) {
    state.locked = false;
    if (els.againBtn) els.againBtn.hidden = false;
    if (statusMsg) setStatus(statusMsg, !!isErr);
    stopScanner();
  }

  function showMiss(ean, off, reason) {
    var html = "<section class=\"panel scan-result-panel\">";
    html += "<h2>Kein Treffer in der Kaufhistorie</h2>";
    html += "<p class=\"sync-stamp\">EAN " + escapeHtml(ean);
    if (off && off.query) html += " · OFF: " + escapeHtml(off.query);
    html += "</p>";
    html += "<p class=\"muted\">" + escapeHtml(reason || "Artikel ist nicht in deiner Lidl-Plus-Historie (oder Non‑Lidl).") + "</p>";
    html += "</section>";
    var offers = offersForScan(null, off && off.query);
    html += renderOffersSection(
      "Aktuelle Angebote",
      offers,
      "Keine passenden Coupons/Leaflet zu diesem Scan."
    );
    if (els.results) els.results.innerHTML = html;
    if (els.confirm) {
      els.confirm.hidden = true;
      els.confirm.innerHTML = "";
    }
    finishIdle(
      offers.length
        ? "Keine Historie — " + offers.length + " Angebot(e) zum Scan."
        : "Kein Historie-Treffer — erneut scannen oder schließen.",
      !offers.length
    );
  }

  function showProductResult(product, meta) {
    var offQuery = meta && meta.offQuery;
    var offers = offersForScan(product, offQuery);
    var alts = relatedHistoryProducts(product, offQuery, 4);
    var html = "";
    html += "<section class=\"panel scan-result-panel\">";
    html += "<h2>" + escapeHtml(product.name) + "</h2>";
    html += "<p class=\"sync-stamp\">Dein Kauf</p>";
    if (offQuery) {
      html += "<p class=\"sync-stamp\">OFF: " + escapeHtml(offQuery) + " · EAN " + escapeHtml(meta.ean || "") + "</p>";
    } else if (meta && meta.ean) {
      html += "<p class=\"sync-stamp\">EAN " + escapeHtml(meta.ean) + " (gespeichert)</p>";
    }
    html += "<table class=\"buy-stats\"><thead><tr><th>×</th><th>Zuletzt</th><th>Letzter €</th><th>Min €</th></tr></thead><tbody><tr>";
    html += "<td>" + (product.buy_count || 0) + "</td>";
    html += "<td>" + escapeHtml((product.last_bought || "").slice(0, 10)) + "</td>";
    html += "<td>" + money(product.last_price).replace(" €", "") + "</td>";
    html += "<td>" + money(product.min_price).replace(" €", "") + "</td>";
    html += "</tr></tbody></table></section>";

    html += renderOffersSection(
      "Angebote (günstig zuerst)",
      offers,
      "Kein aktuelles Coupon/Leaflet zu diesem Scan."
    );

    if (alts.length) {
      html += "<section class=\"panel scan-result-panel\"><h2>Alternativprodukte</h2>";
      html += "<p class=\"muted\">Andere Käufe derselben Produktfamilie, sortiert nach letztem Preis.</p></section>";
      alts.forEach(function (item) {
        // Only that product's offers — family-wide deals already listed above.
        html += renderProductBlock(item.product, "Alternative", null);
      });
    }

    if (els.results) els.results.innerHTML = html;
    if (els.confirm) {
      els.confirm.hidden = true;
      els.confirm.innerHTML = "";
    }
    finishIdle(
      "Kauf: " + product.name + " · " + offers.length + " Angebot(e)" +
        (alts.length ? " · " + alts.length + " Alternative(n)" : ""),
      false
    );
  }

  function showConfirm(ean, off, candidates) {
    var html = "<section class=\"panel scan-result-panel\">";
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
    if (els.confirm) {
      els.confirm.hidden = false;
      els.confirm.innerHTML = html;
    }
    if (els.results) els.results.innerHTML = "";
    if (els.againBtn) els.againBtn.hidden = true;
    stopScanner();
    if (els.confirm) {
      els.confirm.querySelectorAll("button.confirm-item").forEach(function (btn) {
        btn.addEventListener("click", function () {
          var idx = Number(btn.getAttribute("data-idx"));
          if (idx < 0) {
            els.confirm.hidden = true;
            showMiss(ean, off, "Du hast keins der Vorschläge gewählt.");
            return;
          }
          var chosen = candidates[idx].product;
          persistEan(ean, chosen.art_id).then(function () {
            showProductResult(chosen, { ean: ean, offQuery: off && off.query });
          });
        });
      });
    }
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
      .catch(function () {});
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
        // Show Kauf immediately; enrich offers with OFF name when available.
        showProductResult(product, { ean: ean });
        lookupOff(ean)
          .then(function (off) {
            if (off && off.ok && off.query) {
              showProductResult(product, { ean: ean, offQuery: off.query });
            }
          })
          .catch(function () {});
        return;
      }
    }

    lookupOff(ean)
      .then(function (off) {
        if (!off || !off.ok) {
          showMiss(
            ean,
            null,
            "Nicht in Open Food Facts — und ohne OFF-Name kein Historie-Match."
          );
          return;
        }
        var candidates = rankProducts(off);
        if (!candidates.length) {
          showMiss(
            ean,
            off,
            "OFF: „" + (off.query || "?") + "“. In der Kaufhistorie oft nur Kurzname auf dem Bon " +
              "(z.B. „Frischkäse Kräuter“) — kein sicherer Treffer auf den OFF-Namen."
          );
          return;
        }
        showConfirm(ean, off, candidates);
        setStatus("Bitte Produkt bestätigen (Top " + candidates.length + ").", false);
      })
      .catch(function (err) {
        showMiss(
          ean,
          null,
          "Lookup fehlgeschlagen: " + (err && err.message ? err.message : err)
        );
      });
  }

  function stopScanner() {
    if (!state.scanner) return Promise.resolve();
    var sc = state.scanner;
    state.scanner = null;
    return sc
      .stop()
      .catch(function () {})
      .then(function () {
        try { sc.clear(); } catch (e) { /* ignore */ }
      });
  }

  function startScanner() {
    if (!els.reader) {
      setStatus("Scanner-UI fehlt.", true);
      return Promise.resolve();
    }
    if (typeof Html5Qrcode === "undefined") {
      setStatus("Scanner-Bibliothek nicht geladen — EAN unten eintippen.", true);
      return Promise.resolve();
    }
    return stopScanner().then(function () {
      if (els.reader) els.reader.innerHTML = "";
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
      state.lastEan = null;
      state.locked = false;
      return state.scanner
        .start(
          { facingMode: "environment" },
          {
            fps: 10,
            // Square-ish box: works for horizontal and vertical EAN on packs.
            qrbox: function (viewW, viewH) {
              var side = Math.floor(Math.min(viewW, viewH) * 0.78);
              side = Math.max(180, Math.min(side, 280));
              return { width: side, height: side };
            },
          },
          function (decoded) { handleEan(decoded); },
          function () {}
        )
        .then(function () { setStatus("Kamera aktiv — Barcode vorhalten.", false); })
        .catch(function (err) {
          setStatus("Kamera nicht verfügbar (" + err + "). EAN unten eingeben.", true);
        });
    });
  }

  function loadJson(url) {
    return fetch(url, { credentials: "same-origin", cache: "no-store" }).then(function (r) {
      if (!r.ok) throw new Error(url + " " + r.status);
      return r.json();
    });
  }

  function ensureData() {
    if (state.dataReady) return state.dataReady;
    setStatus("Lade Catalog…", false);
    state.dataReady = Promise.all([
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
      })
      .catch(function (err) {
        state.dataReady = null;
        setStatus("Catalog laden fehlgeschlagen: " + err, true);
        throw err;
      });
    return state.dataReady;
  }

  function resetResultUi() {
    if (els.results) els.results.innerHTML = "";
    if (els.confirm) {
      els.confirm.hidden = true;
      els.confirm.innerHTML = "";
    }
    if (els.againBtn) els.againBtn.hidden = true;
    if (els.manual) els.manual.value = "";
    state.lastEan = null;
    state.locked = false;
  }

  var libUrl = cfg.html5QrcodeUrl || "https://cdn.jsdelivr.net/npm/html5-qrcode@2.3.8/html5-qrcode.min.js";
  var libReady = null;

  function loadScript(src) {
    return new Promise(function (resolve, reject) {
      if (typeof Html5Qrcode !== "undefined") {
        resolve();
        return;
      }
      if (document.querySelector('script[data-scan-lib="1"]')) {
        var wait = setInterval(function () {
          if (typeof Html5Qrcode !== "undefined") {
            clearInterval(wait);
            resolve();
          }
        }, 50);
        return;
      }
      var s = document.createElement("script");
      s.src = src;
      s.async = true;
      s.setAttribute("data-scan-lib", "1");
      s.onload = function () { resolve(); };
      s.onerror = function () { reject(new Error("script " + src)); };
      document.head.appendChild(s);
    });
  }

  function ensureLib() {
    if (!libReady) libReady = loadScript(libUrl);
    return libReady;
  }

  function openModal() {
    if (!els.modal) return;
    resetResultUi();
    if (typeof els.modal.showModal === "function") {
      if (!els.modal.open) els.modal.showModal();
    } else {
      els.modal.hidden = false;
    }
    document.body.classList.add("scan-modal-open");
    setStatus("Lade Scanner…", false);
    ensureLib()
      .then(function () { return ensureData(); })
      .then(function () { return startScanner(); })
      .catch(function (err) {
        setStatus("Scanner starten fehlgeschlagen: " + err, true);
      });
  }

  function closeModal() {
    stopScanner();
    if (els.modal) {
      if (typeof els.modal.close === "function" && els.modal.open) {
        els.modal.close();
      } else {
        els.modal.hidden = true;
      }
    }
    document.body.classList.remove("scan-modal-open");
  }

  if (els.openBtn) {
    els.openBtn.addEventListener("click", function (ev) {
      ev.preventDefault();
      openModal();
    });
  }
  if (els.closeBtn) {
    els.closeBtn.addEventListener("click", function () { closeModal(); });
  }
  if (els.modal) {
    els.modal.addEventListener("close", function () {
      stopScanner();
      document.body.classList.remove("scan-modal-open");
    });
    els.modal.addEventListener("cancel", function () { stopScanner(); });
  }
  if (els.againBtn) {
    els.againBtn.addEventListener("click", function () {
      resetResultUi();
      ensureLib()
        .then(function () { return ensureData(); })
        .then(function () { return startScanner(); });
    });
  }
  if (els.manualBtn && els.manual) {
    els.manualBtn.addEventListener("click", function () {
      handleEan(els.manual.value);
    });
    els.manual.addEventListener("keydown", function (ev) {
      if (ev.key === "Enter") handleEan(els.manual.value);
    });
  }

  window.LidlScan = {
    open: openModal,
    close: closeModal,
    stop: stopScanner,
  };

  if (modalMode) {
    if (location.hash === "#scan") openModal();
  } else if (autoStart) {
    ensureLib()
      .then(function () { return ensureData(); })
      .then(function () { return startScanner(); })
      .catch(function (err) {
        setStatus("Start fehlgeschlagen: " + err, true);
      });
  }
})();
