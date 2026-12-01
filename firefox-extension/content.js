// content.js - Ferospark LDM
// Smart floating button: YouTube → YouTubeDialog, stream → StreamDialog

(function () {
  'use strict';

  // Identifies this copy of the script; buttons tagged with another id were
  // left behind by an older copy (extension update/reload) and get purged.
  const LDM_INSTANCE = Date.now().toString(36) + Math.random().toString(36).slice(2, 8);

  // ── Video Buttons on/off (popup toggle, storage key videoButtons) ─────────
  // Hidden via visibility, not display: the sweep below rewrites host display
  // constantly. Declared up here so every overlay sees the setting.
  var _ldmButtonsShown = true;
  function applyButtonsShown(host) {
    if (_ldmButtonsShown) host.style.removeProperty('visibility');
    else host.style.setProperty('visibility', 'hidden', 'important');
  }
  function applyButtonsShownAll() {
    document.querySelectorAll('[data-ldm-host]').forEach(applyButtonsShown);
  }
  try {
    var _ldmStore = (typeof browser !== 'undefined') ? browser : chrome;
    _ldmStore.storage.local.get('videoButtons').then(function(r) {
      _ldmButtonsShown = r.videoButtons !== false;
      applyButtonsShownAll();
    });
    _ldmStore.storage.onChanged.addListener(function(ch) {
      if (!ch.videoButtons) return;
      _ldmButtonsShown = ch.videoButtons.newValue !== false;
      applyButtonsShownAll();
    });
  } catch (e) {}

  const YOUTUBE_HOSTS = ['youtube.com', 'youtu.be', 'youtube-nocookie.com'];

  function isYouTubePage() {
    const host = window.location.hostname.replace('www.', '');
    const path = window.location.pathname;
    return YOUTUBE_HOSTS.some(h => host.includes(h)) &&
      (path.includes('/watch') || path.includes('/shorts') || host === 'youtu.be');
  }

  // ── Stream detection ──────────────────────────────────────────────────────
  function detectStream(video) {
    if (!video) video = document.querySelector('video');
    if (!video) return { url: null, isHLS: false };
    let url = null, isHLS = false;
    if (video.src && !video.src.startsWith('blob:')) {
      url = video.src; isHLS = url.includes('.m3u8');
    } else {
      const source = video.querySelector('source');
      if (source && source.src && !source.src.startsWith('blob:')) {
        url = source.src; isHLS = url.includes('.m3u8');
      }
    }
    if (!url && window.hls && window.hls.url) { url = window.hls.url; isHLS = true; }
    if (!url) { try { if (window.videojs) {
      const p = Object.values(window.videojs.getPlayers ? window.videojs.getPlayers() : {})[0];
      if (p) { url = p.currentSrc(); isHLS = url && url.includes('.m3u8'); }
    }} catch(e) {} }
    if (!url) { try { if (window.jwplayer) {
      const p = window.jwplayer(), item = p && p.getPlaylistItem && p.getPlaylistItem();
      if (item) { url = item.file || (item.sources && item.sources[0] && item.sources[0].file); isHLS = url && url.includes('.m3u8'); }
    }} catch(e) {} }
    return { url: url || null, isHLS: !!isHLS };
  }

  // ── Relay through background.js (avoids iframe CORS) ─────────────────────
  function relayToBridge(url, type, filename, referer) {
    return new Promise((resolve, reject) => {
      chrome.runtime.sendMessage(
        { action: 'bridge', url, type, filename, referer },
        (resp) => {
          if (chrome.runtime.lastError) reject(chrome.runtime.lastError);
          else if (resp && resp.ok) resolve();
          else reject(new Error('bridge failed'));
        }
      );
    });
  }

  function resolveFilename(url, pageTitle) {
    const videoExts = ['mp4','mkv','webm','avi','mov','ts','flv','m4v'];
    const pathPart = url.split('?')[0].split('/').pop();
    if (pathPart && pathPart.includes('.')) {
      const ext = pathPart.split('.').pop().toLowerCase();
      if (videoExts.includes(ext)) return pathPart;
    }
    const urlExt = (() => {
      const e = url.split('?')[0].split('.').pop().toLowerCase();
      return videoExts.includes(e) ? e : 'mp4';
    })();
    if (pageTitle && pageTitle.trim()) {
      const safe = pageTitle.trim()
        .replace(/[^\w\s\-]/g, '').replace(/\s+/g, '_')
        .slice(0, 60).replace(/_+$/, '');
      if (safe) return `${safe}.${urlExt}`;
    }
    const now = new Date();
    const ts = now.getFullYear() + '-' +
      String(now.getMonth() + 1).padStart(2, '0') + '-' +
      String(now.getDate()).padStart(2, '0') + '_' +
      String(now.getHours()).padStart(2, '0') + '-' +
      String(now.getMinutes()).padStart(2, '0') + '-' +
      String(now.getSeconds()).padStart(2, '0');
    return `video_${ts}.${urlExt}`;
  }

  // ── URL normalizer — strips /e/, /embed/ iframe prefixes ─────────────────
  function normalizeStreamUrl(url) {
    try {
      var u = new URL(url);
      u.pathname = u.pathname.replace(/^\/e\//, '/').replace(/^\/embed\//, '/');
      ['__cft__', '__tn__', '_nc_cat', '_nc_sid', 'paipv', 'eav'].forEach(function(p) {
        u.searchParams.delete(p);
      });
      return u.toString();
    } catch(e) { return url; }
  }

  // Story URL patterns — no overlay, no download attempt
  var STORY_PATTERNS = [
    /facebook\.com\/stories\//,
    /facebook\.com\/story\.php/,
    /instagram\.com\/stories\//,
  ];
  function isStoryUrl(url) {
    return STORY_PATTERNS.some(function(p) { return p.test(url); });
  }

  // Returns true if the current URL is a specific Facebook video/reel page
  // (not the homepage, feed, groups, or /reels/ browse page).
  function isFacebookVideoPage(url) {
    try {
      var u    = new URL(url);
      var host = u.hostname;
      if (!host.includes('facebook.com') && !host.includes('fb.watch')) return false;
      if (host.includes('fb.watch')) return true;   // fb.watch/XXXX short links
      var path = u.pathname;
      return (
        /[?&]v=\d+/.test(u.search)           ||  // /watch?v=123
        /\/reel(\/|$)/.test(path)             ||  // /reel/ID or bare /reel/ (LDM shows paste dialog for bare)
        /\/videos\/(?:[^/]+\/)?\d+/.test(path) ||  // /username/videos/ID, /videos/pcb.POST/ID (multi-video post), /videos/title/ID
        /\/share\/[vr]\//.test(path)              // /share/v/ID or /share/r/ID
      );
    } catch(e) { return false; }
  }

  // Overlay suppression rules for social platforms
  // Returns true if overlay should be suppressed on this page
  function isSuppressedPage(url) {
    if (isStoryUrl(url)) return true;
    // Facebook: only show capture button on specific video/reel pages.
    // Suppress homepage, feed, groups, /reels/ browse — anything not a video page.
    try {
      var h = new URL(url).hostname;
      if (h.includes('facebook.com')) {
        if (!isFacebookVideoPage(url)) return true;
      }
      // MEGA: player uses blob: URLs backed by client-side decryption;
      // neither direct capture nor yt-dlp can handle it.
      if (h.endsWith('mega.nz') || h.endsWith('mega.co.nz')) return true;
    } catch(e) {}
    return false;
  }

  // YouTube homepage/browse — suppress overlay per-video (not in isSuppressedPage,
  // because YouTube SPA may mutate DOM before URL updates, blocking attachToVideos).
  function isYouTubeNonVideo() {
    const host = window.location.hostname.replace('www.', '');
    return YOUTUBE_HOSTS.some(h => host.includes(h)) && !isYouTubePage();
  }

  // Social domains — use CDN store + yt-dlp fallback, not direct page URL
  var SOCIAL_DOMAINS = ['facebook.com', 'fb.watch', 'twitter.com', 'x.com', 'instagram.com', 'tiktok.com'];
  function isSocialDomain(url) {
    try { var h = new URL(url).hostname; return SOCIAL_DOMAINS.some(function(d) { return h.includes(d); }); }
    catch(e) { return false; }
  }

  // CF domains (luluvdo etc.) — always page URL → yt-dlp
  var CF_DOMAINS = ['luluvid.com', 'luluvdo.com', 'lulustream.com', 'doodstream.com', 'dood.watch', 'dood.to'];
  // Lulu keeps moving domains (luluvdo → luluvid → luluvido…): any lulu*
  // host except lulucdn (thumbnails).
  var LULU_HOST = /(?:^|\.)lulu(?!cdn)[a-z]*\.[a-z]+$/;
  function isCFProtected(url) {
    try { var h = new URL(url).hostname; return LULU_HOST.test(h) || CF_DOMAINS.some(function(d) { return h.includes(d); }); }
    catch(e) { return false; }
  }

  // Reddit — the feed URL (reddit.com/) says nothing about which post is
  // playing, and Reddit 403s yt-dlp anyway. Each post is a <shreddit-post>
  // whose content-href is the hosted media page (redgifs.com/watch/…, etc.)
  // and whose permalink is the post. Players live in shadow DOM, so walk up
  // through shadow hosts as well as parents.
  function isRedditPage() {
    return /(?:^|\.)reddit\.com$/.test(window.location.hostname);
  }
  function redditPostFor(el) {
    var depth = 0;
    while (el && depth < 60) {
      if (el.tagName && el.tagName.toLowerCase() === 'shreddit-post') return el;
      el = el.parentElement || (el.getRootNode && el.getRootNode().host) || null;
      depth++;
    }
    return null;
  }
  function redditPostTitle(el) {
    var post = redditPostFor(el);
    return post ? post.getAttribute('post-title') : null;
  }
  // The player element (<shreddit-player>) carries the video's signed HLS
  // playlist in its src. Prefer the player hosting this <video>; otherwise
  // the post's own player.
  var REDDIT_PLAYER_SEL = 'shreddit-player[src], shreddit-player-2[src]';
  function redditHlsFor(videoEl, post) {
    var cands = [];
    var host = videoEl && videoEl.getRootNode && videoEl.getRootNode().host;
    if (host) cands.push(host);
    if (post) {
      post.querySelectorAll(REDDIT_PLAYER_SEL).forEach(function(p) { cands.push(p); });
      if (post.shadowRoot) post.shadowRoot.querySelectorAll(REDDIT_PLAYER_SEL).forEach(function(p) { cands.push(p); });
    }
    for (var i = 0; i < cands.length; i++) {
      var src = cands[i].getAttribute && cands[i].getAttribute('src');
      if (src && /\.m3u8(?:$|\?)/i.test(src)) {
        try { return new URL(src, window.location.origin).toString(); } catch (e) {}
      }
    }
    return null;
  }
  function redditTargetFor(el) {
    var videoEl = el && el.tagName && el.tagName.toLowerCase() === 'video' ? el : null;
    el = redditPostFor(el);
    if (!el) return null;
    var content = el.getAttribute('content-href') || '';
    try {
      var cu = new URL(content, window.location.origin);
      if (!/(?:^|\.)(?:reddit\.com|redd\.it)$/.test(cu.hostname)) {
        if (cu.hostname.includes('redgifs.com')) cu.pathname = cu.pathname.replace(/^\/ifr\//, '/watch/');
        return cu.toString();
      }
    } catch (e) {}
    // Reddit-hosted video (v.redd.it): yt-dlp now needs a Reddit login for
    // post pages (403 / "Account authentication is required"), so send the
    // player's own playlist, which downloads without one.
    var hls = redditHlsFor(videoEl, el);
    if (hls) return hls;
    var permalink = el.getAttribute('permalink');
    if (permalink) {
      try { return new URL(permalink, window.location.origin).toString(); } catch (e) {}
    }
    return null;
  }
  // RedGifs embeds (the iframe Reddit's feed uses: redgifs.com/ifr/<id>) play
  // a blob-backed HLS stream, so the video's own src is useless and the tab's
  // m3u8 store may hold a neighbouring post. The id in the frame URL is exact.
  function redgifsWatchUrl() {
    if (!/(?:^|\.)redgifs\.com$/.test(window.location.hostname)) return null;
    var m = window.location.pathname.match(/^\/(?:ifr|watch)\/([A-Za-z0-9]+)/);
    return m ? 'https://www.redgifs.com/watch/' + m[1].toLowerCase() : null;
  }

  // All <video> elements, including ones inside open shadow roots.
  function allVideosDeep(root) {
    var out = [];
    (function walk(node) {
      node.querySelectorAll('video').forEach(function(v) { out.push(v); });
      node.querySelectorAll('*').forEach(function(e) { if (e.shadowRoot) walk(e.shadowRoot); });
    })(root || document);
    return out;
  }
  // {url, title} for the post whose video is playing (popup Capture button).
  function playingRedditTarget() {
    var vids = allVideosDeep();
    var pick = vids.filter(function(v) { return !v.paused && !v.ended; })[0] ||
               window._ldmLastHoveredVideo || null;
    // Nothing playing: a post page (/comments/) is unambiguous on its own.
    if (!(pick && redditPostFor(pick)) && /\/comments\//.test(window.location.pathname)) {
      pick = document.querySelector('shreddit-post');
    }
    // Feed embeds (RedGifs etc.) play inside cross-origin iframes this frame
    // can't inspect, so take the post that fills most of the viewport.
    if (!(pick && redditPostFor(pick))) pick = mostVisibleRedditPost();
    var url = pick && redditTargetFor(pick);
    return url ? { url: url, title: redditPostTitle(pick) } : null;
  }
  function mostVisibleRedditPost() {
    var best = null, bestArea = 0, vh = window.innerHeight, vw = window.innerWidth;
    document.querySelectorAll('shreddit-post').forEach(function(p) {
      var r = p.getBoundingClientRect();
      var h = Math.min(r.bottom, vh) - Math.max(r.top, 0);
      var w = Math.min(r.right, vw) - Math.max(r.left, 0);
      var area = h > 0 && w > 0 ? h * w : 0;
      if (area > bestArea) { bestArea = area; best = p; }
    });
    return best;
  }

  // Extract Twitter status ID from page URL
  function getTwitterStatusId(url) {
    var m = url.match(/\/status\/(\d+)/);
    return m ? m[1] : null;
  }

  // Extract Facebook/Instagram video ID from page URL
  function getFbVideoId(url) {
    // Numeric ID: /videos/ID, /reel/ID, watch?v=ID. In /videos/pcb.POST/ID or
    // /videos/title/ID the video's own ID is the last part.
    var m = url.match(/\/videos\/[^/?#]+\/(\d+)/);
    if (m) return m[1];
    m = url.match(/(?:reel|video|watch(?:\?v=)|videos)\/?([\d]+)/);
    if (m) return m[1];
    // Alphanumeric share URLs: /share/v/ID or /share/r/ID
    m = url.match(/[?&]v=(\d+)/);   // /watch/?v=ID
    if (m) return m[1];
    m = url.match(/\/share\/[vr]\/([A-Za-z0-9_\-]+)/);
    if (m) return m[1];
    return null;
  }
  // ── Smart capture ─────────────────────────────────────────────────────────
  // Walk up from video element to find nearest post permalink in feed DOM.
  function extractPostUrl(videoEl) {
    if (!videoEl) return null;
    var host = window.location.hostname;
    var patterns = [];
    if (host.includes('instagram.com')) {
      patterns = [/^\/(?:p|reel|reels|tv)\/[A-Za-z0-9_\-]+\/?$/];
    } else if (host.includes('facebook.com') || host.includes('fb.watch')) {
      // Require an ID after reel/watch/videos — bare /reel/ anchors are useless
      patterns = [/\/reel\/\d+/, /\/videos\/(?:[^/]+\/)?\d+/, /\/watch\/\?v=\d+/, /[?&]v=\d+/];
    } else if (host.includes('twitter.com') || host.includes('x.com')) {
      patterns = [/\/status\/\d+/];
    }
    if (!patterns.length) return null;
    var el = videoEl.parentElement;
    var depth = 0;
    while (el && depth < 40) {
      var links = el.querySelectorAll('a[href]');
      for (var i = 0; i < links.length; i++) {
        var href = links[i].getAttribute('href') || '';
        for (var j = 0; j < patterns.length; j++) {
          if (patterns[j].test(href)) {
            try { return new URL(href, window.location.origin).toString(); }
            catch(e) { return null; }
          }
        }
      }
      el = el.parentElement;
      depth++;
    }
    return null;
  }

  // TikTok plays through blob: URLs and recycles its <video> elements as the
  // feed scrolls, and it preloads the next videos — so a captured CDN URL can't
  // be tied to the clip on screen. The player wrapper's id does carry the post
  // ID (div#xgwrapper-<n>-<videoId>), read fresh at click time; yt-dlp takes
  // the permalink. Returns { url, id } or null.
  function tiktokPost(videoEl) {
    if (!window.location.hostname.includes('tiktok.com')) return null;
    var id = null, el = videoEl;
    for (var k = 0; el && k < 15 && !id; k++, el = el.parentElement) {
      var m = el.id && /^xgwrapper-\d+-(\d{8,})$/.exec(el.id);
      if (m) id = m[1];
    }
    if (!id) {
      var pm = window.location.pathname.match(/\/video\/(\d{8,})/);
      if (pm) id = pm[1];
    }
    if (!id) return null;
    var user = '';
    var card = videoEl && videoEl.closest && videoEl.closest('article');
    var a = card && card.querySelector('a[href^="/@"]');
    var um = a && /^\/@([\w.\-]+)/.exec(a.getAttribute('href'));
    if (um) user = um[1];
    return { url: 'https://www.tiktok.com/@' + user + '/video/' + id, id: id };
  }

  // X / Twitter streams through DASH/HLS, so a sniffed video.twimg.com URL is
  // usually one .m4s chunk (no header → unplayable), and on the home feed it
  // may belong to whichever video autoplayed last. The tweet itself is the
  // only reliable handle: its own permalink is the <a href="/user/status/ID">
  // around the tweet's <time>, read fresh at click time; yt-dlp takes it.
  // A video inside a quoted tweet uses the quoted tweet's ID when the quote
  // card exposes one. Returns { url, id } or null.
  function twitterPost(videoEl) {
    var host = window.location.hostname;
    if (!/(^|\.)(x|twitter)\.com$/.test(host)) return null;
    var STATUS = /^\/([A-Za-z0-9_]{1,30})\/status\/(\d{6,})/;
    function fromHref(href) {
      var p = '';
      try { p = new URL(href, window.location.origin).pathname; } catch (e) { return null; }
      var m = STATUS.exec(p);
      return m ? { url: 'https://x.com/' + m[1] + '/status/' + m[2], id: m[2] } : null;
    }
    var art = videoEl && videoEl.closest && videoEl.closest('article');
    if (art) {
      // Quoted tweet: a role=link card inside the article that holds the video
      var quote = videoEl.closest('div[role="link"]');
      if (quote && art.contains(quote)) {
        var qa = quote.querySelector('a[href*="/status/"]');
        var q = qa && fromHref(qa.getAttribute('href'));
        if (q) return q;
      }
      var times = art.querySelectorAll('a[href*="/status/"] time');
      for (var i = 0; i < times.length; i++) {
        var a = times[i].closest('a');
        if (quote && quote.contains(a)) continue;
        var r = a && fromHref(a.getAttribute('href'));
        if (r) return r;
      }
    }
    // Opened tweet page (/user/status/ID or its /video/1 view)
    return fromHref(window.location.pathname);
  }

  function captureVideo(videoEl) {
    if (isYouTubePage()) {
      return relayToBridge(window.location.href, 'youtube', 'youtube');
    }

    const pageUrl = normalizeStreamUrl(window.location.href);

    if (isStoryUrl(pageUrl)) {
      return Promise.reject(new Error('Story — not downloadable'));
    }

    const rgUrl = redgifsWatchUrl();
    if (rgUrl) {
      // Referer must be RedGifs, not the embedding tab — media.redgifs.com
      // 403s video requests referred from reddit.com (hotlink protection).
      return relayToBridge(rgUrl, 'stream_hls', resolveFilename(rgUrl, document.title), rgUrl);
    }

    // CF-only domains (luluvdo etc.) — page URL → yt-dlp
    if (isCFProtected(pageUrl)) {
      const filename = resolveFilename(pageUrl, document.title);
      return relayToBridge(pageUrl, 'stream_hls', filename);
    }

    // Facebook video page: address bar URL → yt-dlp directly.
    // isFacebookVideoPage requires an ID in the URL, so this is always a valid permalink.
    if (isFacebookVideoPage(pageUrl)) {
      const filename = resolveFilename(pageUrl, document.title);
      return Promise.resolve(relayToBridge(pageUrl, 'stream_hls', filename));
    }

    // TikTok: the post on screen, by ID → yt-dlp (never a guessed CDN URL)
    const tt = tiktokPost(videoEl);
    if (tt) {
      return Promise.resolve(relayToBridge(tt.url, 'stream_hls', 'tiktok_' + tt.id + '.mp4'));
    }

    // X / Twitter: the tweet that holds this video → yt-dlp (never a sniffed chunk)
    const tw = twitterPost(videoEl);
    if (tw) {
      return Promise.resolve(relayToBridge(tw.url, 'stream_hls', 'twitter_' + tw.id + '.mp4', tw.url));
    }

    // Social domains (Instagram, Twitter, TikTok — not Facebook feed, handled above)
    if (isSocialDomain(pageUrl)) {
      return new Promise((resolve, reject) => {
        // Priority 1: CDN entry on THIS video element (set at play time)
        // Most accurate for feed pages with multiple videos
        if (videoEl && videoEl._ldmCdnEntry) {
          const entry    = videoEl._ldmCdnEntry;
          const filename = resolveSocialFilename(entry, pageUrl);
          resolve(relayToBridge(entry.cdnUrl, 'stream_hls', filename));
          return;
        }
        // Priority 2: DOM traversal -- find post permalink from feed article
        // e.g. instagram.com/reels/ID/ from the <a> wrapping the video
        const postUrl = extractPostUrl(videoEl);
        if (postUrl && postUrl !== pageUrl) {
          const filename = resolveFilename(postUrl, document.title);
          resolve(relayToBridge(postUrl, 'stream_hls', filename));
          return;
        }
        // Priority 3: tab-level CDN store (post/reel pages, single video)
        const videoId = getFbVideoId(pageUrl) || getTwitterStatusId(pageUrl);
        chrome.runtime.sendMessage(
          { action: 'getSocialVideo', videoId: videoId },
          (resp) => {
            if (!chrome.runtime.lastError && resp && resp.entry) {
              const entry    = resp.entry;
              const filename = resolveSocialFilename(entry, pageUrl);
              resolve(relayToBridge(entry.cdnUrl, 'stream_hls', filename));
              return;
            }
            // Priority 4: page URL -> yt-dlp
            const url4     = postUrl || pageUrl;
            const filename = resolveFilename(url4, document.title);
            resolve(relayToBridge(url4, 'stream_hls', filename));
          }
        );
      });
    }

    if (isRedditPage()) {
      const target = redditTargetFor(videoEl);
      if (target) {
        const filename = resolveFilename(target, redditPostTitle(videoEl) || document.title);
        return relayToBridge(target, 'stream_hls', filename);
      }
    }

    // Non-social: check this specific video's own src first (handles pages
    // with multiple <video> elements — tab-level m3u8 store is shared and
    // would otherwise return the same URL for every Capture button).
    const own = detectStream(videoEl);
    if (own.url) {
      const filename = resolveFilename(own.url, document.title);
      return relayToBridge(own.url, 'stream_hls', filename);
    }
    // No direct src (blob-backed player) — fall back to tab-level m3u8 store.
    return new Promise((resolve, reject) => {
      chrome.runtime.sendMessage({ action: 'getM3u8' }, (resp) => {
        if (!chrome.runtime.lastError && resp && resp.url) {
          const filename = resolveFilename(resp.url, document.title);
          resolve(relayToBridge(resp.url, 'stream_hls', filename));
          return;
        }
        const filename = resolveFilename(pageUrl, document.title);
        resolve(relayToBridge(pageUrl, 'stream_hls', filename));
      });
    });
  }

  // What the Download button will hand LDM for this video: the same routing
  // as captureVideo, reduced to a label for the overlay's tag. PAGE means no
  // stream was found and LDM will resolve the page link itself (yt-dlp).
  function kindFromUrl(url) {
    var path = '';
    try { path = new URL(url, window.location.href).pathname.toLowerCase(); } catch (e) { path = String(url).toLowerCase(); }
    if (path.indexOf('.m3u8') !== -1) return 'HLS';
    if (path.indexOf('.mpd')  !== -1) return 'DASH';
    var m = path.match(/\.(mp4|webm|mkv|mov|m4v|flv|ts)$/);
    return m ? m[1].toUpperCase() : 'VIDEO';
  }

  // `rescan` re-walks the DOM for the post link; otherwise the per-video
  // result is reused. extractPostUrl can visit every link on the page up to
  // 40 times over, which is too costly to repeat on every play event of every
  // video in a Facebook feed — so only a hover (user-paced) refreshes it.
  function streamKind(video, cb, rescan) {
    var pageUrl = normalizeStreamUrl(window.location.href);
    if (redgifsWatchUrl() || isCFProtected(pageUrl) || isFacebookVideoPage(pageUrl)) return cb('PAGE');

    function ask(msg, pick) {
      try {
        chrome.runtime.sendMessage(msg, function(resp) {
          if (chrome.runtime.lastError) return cb('PAGE');
          cb(pick(resp));
        });
      } catch (e) { cb('PAGE'); }   // extension reloaded under the page
    }

    if (tiktokPost(video) || twitterPost(video)) return cb('PAGE');
    if (isRedditPage()) {
      var rt = redditTargetFor(video);
      if (rt) return cb(/\.m3u8(?:$|\?)/i.test(rt) ? 'HLS' : 'PAGE');
    }
    if (isSocialDomain(pageUrl)) {
      if (video._ldmCdnEntry) return cb(kindFromUrl(video._ldmCdnEntry.cdnUrl));
      if (rescan || !('_ldmPostUrl' in video)) video._ldmPostUrl = extractPostUrl(video);
      var postUrl = video._ldmPostUrl;
      if (postUrl && postUrl !== pageUrl) return cb('PAGE');
      var videoId = getFbVideoId(pageUrl) || getTwitterStatusId(pageUrl);
      return ask({ action: 'getSocialVideo', videoId: videoId }, function(resp) {
        return resp && resp.entry ? kindFromUrl(resp.entry.cdnUrl) : 'PAGE';
      });
    }

    var own = detectStream(video);
    if (own.url) return cb(own.isHLS ? 'HLS' : kindFromUrl(own.url));
    ask({ action: 'getM3u8' }, function(resp) {
      return resp && resp.url ? kindFromUrl(resp.url) : 'PAGE';
    });
  }

  // Generate meaningful social media filenames
  function resolveSocialFilename(entry, pageUrl) {
    try {
      var host = new URL(pageUrl).hostname;
      var ts   = new Date().toISOString().slice(0,19).replace(/[:T]/g,'-');
      if (host.includes('twitter.com') || host.includes('x.com')) {
        var sid = getTwitterStatusId(pageUrl);
        return sid ? 'twitter_' + sid + '.mp4' : 'twitter_' + ts + '.mp4';
      }
      if (host.includes('tiktok.com')) {
        var m = pageUrl.match(/\/video\/(\d+)/);
        return m ? 'tiktok_' + m[1] + '.mp4' : 'tiktok_' + ts + '.mp4';
      }
      if (entry.videoId) {
        if (host.includes('instagram')) return 'instagram_' + entry.videoId + '.mp4';
        if (host.includes('facebook') || host.includes('fb.watch')) return 'facebook_' + entry.videoId + '.mp4';
      }
      return 'social_video_' + ts + '.mp4';
    } catch(e) {
      return 'social_video.mp4';
    }
  }

  // ── Right-click unlock ────────────────────────────────────────────────────
  // Flag on window so repeat clicks don't stack listeners and the popup can
  // show the unlocked state for as long as this page stays loaded.
  function unlockRightClick() {
    if (window._ldmRightClickUnlocked) return;
    window._ldmRightClickUnlocked = true;
    // Window capture runs before any page handler on document/body/elements
    // (incl. oncontextmenu="return false"); right-button mousedown/up too, for
    // "no right click" scripts that alert or block from there.
    const stop = e => e.stopImmediatePropagation();
    window.addEventListener('contextmenu', e => { stop(e); restoreCovers(); }, true);
    window.addEventListener('mousedown', e => {
      if (e.button !== 2) return;
      stop(e);
      uncoverMediaAt(e.clientX, e.clientY);
    }, true);
    ['mouseup', 'auxclick'].forEach(t =>
      window.addEventListener(t, e => { if (e.button === 2) stop(e); }, true));
    // Page listeners registered on window before ours still run first, so make
    // the page's preventDefault() a no-op for contextmenu (Firefox Xray API).
    try {
      const PageEvent = window.wrappedJSObject && window.wrappedJSObject.Event;
      if (PageEvent && typeof exportFunction === 'function') {
        const origPreventDefault = PageEvent.prototype.preventDefault;
        exportFunction(function () {
          if (this.type === 'contextmenu') return;
          return origPreventDefault.call(this);
        }, PageEvent.prototype, { defineAs: 'preventDefault' });
      }
    } catch (e) {}
  }

  // Sites like Instagram/Pinterest lay a transparent div over each image, so a
  // right-click lands on the div and Firefox offers no image items. On a right
  // mousedown, let clicks fall through whatever sits above the image under the
  // cursor; the contextmenu hit-test that follows then finds the <img> itself.
  var coveredEls = [], coverTimer = null;
  function uncoverMediaAt(x, y) {
    restoreCovers();
    var stack = document.elementsFromPoint(x, y);
    var i = stack.findIndex(el => el.tagName === 'IMG' || el.tagName === 'VIDEO');
    if (i <= 0) return;  // nothing under the cursor, or the media is already on top
    var media = stack[i];
    for (var j = 0; j < i; j++) {
      var el = stack[j];
      if (el.contains(media)) continue;  // a wrapper, not a cover
      coveredEls.push([el, el.style.getPropertyValue('pointer-events'),
                       el.style.getPropertyPriority('pointer-events')]);
      el.style.setProperty('pointer-events', 'none', 'important');
    }
    coverTimer = setTimeout(restoreCovers, 1500);  // in case no contextmenu follows
  }
  function restoreCovers() {
    clearTimeout(coverTimer);
    // Next tick: Firefox reads the menu target during the contextmenu dispatch.
    var els = coveredEls; coveredEls = [];
    if (els.length) setTimeout(() => els.forEach(([el, v, prio]) =>
      v ? el.style.setProperty('pointer-events', v, prio) : el.style.removeProperty('pointer-events')), 0);
  }

  // ── Message listener (for popup grab/unlock actions) ──────────────────────
  chrome.runtime.onMessage.addListener((request, sender, sendResponse) => {
    if (request.action === 'unlock') {
      unlockRightClick();
      sendResponse({ status: 'unlocked' });
    } else if (request.action === 'unlockStatus') {
      sendResponse({ unlocked: !!window._ldmRightClickUnlocked });
    } else if (request.action === 'grab') {
      var rt = isRedditPage() && window === window.top ? playingRedditTarget() : null;
      sendResponse(rt ? { url: rt.url, isHLS: true, title: rt.title } : detectStream());
    } else if (request.action === 'storeCdnEntry' && request.entry) {
      // Background intercepted a social CDN URL -- assign to playing video
      var playing = null;
      document.querySelectorAll('video').forEach(function(v) {
        if (!v.paused && !v.ended) playing = v;
      });
      var target = playing || window._ldmLastHoveredVideo;
      if (target) {
        target._ldmCdnEntry = request.entry;
        if (target._ldmRefreshKind) target._ldmRefreshKind();
      }
      sendResponse({ ok: true });
    }
    return true;
  });

  // Overlay icons, drawn rather than emoji so they look the same everywhere.
  var LDM_SVG = '<svg width="13" height="13" viewBox="0 0 16 16" style="flex:none" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" ';
  // Solid arrow over a tray, with a dark rim so it reads as a raised shape.
  var LDM_ICON_DL   = '<svg width="13" height="13" viewBox="0 0 16 16" style="flex:none"><path d="M6 1.5h4v5.2h3L8 11.6 3 6.7h3z" fill="#6cc8ff" stroke="#06223a" stroke-width=".7" stroke-linejoin="round"/><rect x="2.5" y="12.6" width="11" height="2.2" rx="1.1" fill="#6cc8ff" stroke="#06223a" stroke-width=".7"/></svg>';
  var LDM_ICON_SPIN = LDM_SVG + 'stroke-width="1.8"><g><path d="M8 2a6 6 0 1 1-6 6"/><animateTransform attributeName="transform" type="rotate" from="0 8 8" to="360 8 8" dur="1s" repeatCount="indefinite"/></g></svg>';
  var LDM_ICON_OK   = LDM_SVG + 'stroke-width="2"><path d="M3 8.5l3 3 7-7"/></svg>';
  var LDM_ICON_FAIL = LDM_SVG + 'stroke-width="2"><path d="M4 4l8 8M12 4l-8 8"/></svg>';

  // ── Floating overlay ──────────────────────────────────────────────────────
  function createOverlay(video) {
    if (video.hasAttribute('data-ldm-overlay')) return;
    if (video.hasAttribute('data-ldm-dismissed')) return;

    // Suppress overlay on story pages, Facebook dedicated reel pages etc.
    if (isSuppressedPage(window.location.href)) return;

    // YouTube: only show on /watch and /shorts, not homepage/browse/search
    if (isYouTubeNonVideo()) return;

    // Suppress on videos too small to be meaningful (ads, thumbnails)
    const r0 = video.getBoundingClientRect();
    if (r0.width < 120 || r0.height < 80) return;
    // Suppress tiny portrait autoplay story card previews
    if (r0.height > r0.width && video.autoplay && !video.hasAttribute('controls') && r0.width < 160) return;

    video.setAttribute('data-ldm-overlay', '1');
    const isYT = isYouTubePage();
    // Outside YouTube the left tag names the stream LDM will be sent (see
    // streamKind), so it's clear before clicking whether a real stream was
    // found or LDM will fall back to the page link.
    // "Raised navy" look: one top-lit plate (gradient + bright top edge + dark
    // bottom edge) painted on the wrapper; the three parts are transparent
    // and separated by a dark groove with a light line beside it.
    const plateBg   = 'linear-gradient(#2a3a5c 0%, #17233d 48%, #0e172b 52%, #0a1122 100%)';
    const groove    = '1px solid rgba(0,0,0,0.6)';
    const grooveHi  = '1px 0 0 rgba(255,255,255,0.09)';
    const baseBg    = 'transparent';
    const accent    = isYT ? '#ff5148' : '#eef8ff';
    const hoverBg   = isYT ? 'linear-gradient(rgba(255,90,80,0.24), rgba(255,90,80,0.07))'
                           : 'linear-gradient(rgba(120,200,255,0.22), rgba(120,200,255,0.06))';
    const pressBg   = 'linear-gradient(rgba(0,0,0,0.45), rgba(0,0,0,0.15))';
    const label     = isYT ? '&#9654; YouTube'   : LDM_ICON_DL + 'Download';
    const failedTx  = isYT ? '&#10007; Failed'    : LDM_ICON_FAIL + 'Failed';

    // ── Wrapper ───────────────────────────────────────────────────────────────
    const wrapper = document.createElement('div');
    // Fixed, in viewport coordinates: an absolute overlay at a feed video's
    // page position kept the document taller than the viewport, so when
    // Instagram opened a reel viewer (body shrunk to the viewport) the window
    // stayed scrolled, the viewer sat half off-screen and no reel played.
    Object.assign(wrapper.style, {
      position:      'fixed',
      zIndex:        '2147483647',
      display:       'flex',
      alignItems:    'stretch',
      // One line always. A fixed box sizes itself to the space right of its
      // `left`; flush against the right edge of a full-width player (embeds
      // such as vidara, RedGifs inside Reddit) there was only room for
      // "Download", so the longer "Sent to LDM" wrapped onto three lines.
      whiteSpace:    'nowrap',
      pointerEvents: 'all',
      userSelect:    'none',
      touchAction:   'none',
      borderRadius:  isYT ? '5px' : '6px',
      overflow:      'hidden',
      background:    plateBg,
      border:        '1px solid #04070d',
      boxShadow:     'inset 0 1px 0 rgba(255,255,255,0.28), inset 0 -1px 0 rgba(0,0,0,0.6), 0 1px 0 rgba(255,255,255,0.1), 0 3px 9px rgba(0,0,0,0.65)',
    });

    // ── Left tag: "LDM" on YouTube, stream type + LDM elsewhere ───────────────
    // It is also the drag handle, hence the grab cursor.
    const badge = document.createElement('div');
    let kindLbl = null;
    if (isYT) {
      badge.innerHTML = 'LDM';
      Object.assign(badge.style, {
        background:  baseBg,
        color:       '#8fd8ff',
        textShadow:  '0 -1px 0 #000',
        fontFamily:  'sans-serif',
        fontSize:    '9px',
        fontWeight:  '700',
        padding:     '0 7px',
        letterSpacing: '0.1em',
        display:     'flex',
        alignItems:  'center',
        borderRight: groove,
        boxShadow:   grooveHi,
        cursor:      'grab',
      });
    } else {
      kindLbl = document.createElement('div');
      const brand = document.createElement('div');
      brand.textContent = 'LDM';
      Object.assign(kindLbl.style, {
        font: '700 10px/1.1 ui-monospace, monospace', color: '#8fd8ff', letterSpacing: '0.04em',
        textShadow: '0 -1px 0 #000',
      });
      Object.assign(brand.style, {
        font: '500 8.5px/1.2 ui-monospace, monospace', color: '#6f93ad',
      });
      badge.appendChild(kindLbl);
      badge.appendChild(brand);
      Object.assign(badge.style, {
        display:        'flex',
        flexDirection:  'column',
        justifyContent: 'center',
        padding:        '0 9px',
        borderRight:    groove,
        boxShadow:      grooveHi,
        cursor:         'grab',
      });
    }

    // ── Main button ───────────────────────────────────────────────────────────
    const btn = document.createElement('div');
    btn.innerHTML = label;
    Object.assign(btn.style, {
      background:  baseBg,
      color:       accent,
      fontFamily:  'sans-serif',
      fontSize:    '12px',
      fontWeight:  '700',
      padding:     '6px 12px',
      cursor:      'pointer',
      lineHeight:  '1.4',
      display:     'flex',
      alignItems:  'center',
      gap:         isYT ? '5px' : '6px',
      textShadow:  '0 -1px 0 rgba(0,0,0,0.8)',
      borderRight: groove,
      boxShadow:   grooveHi,
    });
    // Pressed = darker and the label drops 1px (height stays the same).
    let over = false;
    const press = down => {
      btn.style.background    = down ? pressBg : (over ? hoverBg : baseBg);
      btn.style.paddingTop    = down ? '7px' : '6px';
      btn.style.paddingBottom = down ? '5px' : '6px';
    };
    btn.addEventListener('mouseenter', () => { over = true;  press(false); });
    btn.addEventListener('mouseleave', () => { over = false; press(false); });
    btn.addEventListener('mousedown',  e => { if (e.button === 0) press(true); });
    btn.addEventListener('mouseup',    () => press(false));
    // The texts differ in width, so re-align to the video after each change.
    const setLabel = html => { btn.innerHTML = html; positionOverlay(video, wrapper); };
    // Quiet send: the text stays "Download" (only dimmed) while the link goes
    // to LDM, and the button leaves the moment LDM has it. Only a failure
    // is spelled out.
    let busy = false;
    // Also reachable through early.js (btn._ldmOnClick) on sites that swallow clicks.
    const onDownloadClick = e => {
      e.stopPropagation(); e.preventDefault();
      if (busy) return;
      busy = true;
      btn.style.opacity = '0.6';
      captureVideo(video)
        .then(() => {
          // Retire it like ×: removeOverlay alone clears data-ldm-overlay, and
          // the next DOM mutation would attach a fresh button to this video.
          video.setAttribute('data-ldm-dismissed', '1');
          removeOverlay(video);
        })
        .catch(() => {
          setLabel(failedTx);
          btn.style.color = '#ef4444';
          btn.style.opacity = '1';
          setTimeout(() => {
            setLabel(label);
            btn.style.color = accent;
            busy = false;
          }, 2000);
        });
    };
    btn._ldmOnClick = onDownloadClick;
    btn.addEventListener('click', onDownloadClick);

    // ── Dismiss button ────────────────────────────────────────────────────────
    const closeBtn = document.createElement('div');
    closeBtn.innerHTML = '&#215;';
    Object.assign(closeBtn.style, {
      background:  baseBg,
      color:       '#7d8ba1',
      textShadow:  '0 -1px 0 #000',
      fontFamily:  'sans-serif',
      fontSize:    '13px',
      fontWeight:  '700',
      padding:     '4px 8px',
      cursor:      'pointer',
      display:     'flex',
      alignItems:  'center',
    });
    closeBtn.addEventListener('mouseenter', () => {
      closeBtn.style.background = 'rgba(239,68,68,0.18)';
      closeBtn.style.color = '#ff6b6b';
    });
    closeBtn.addEventListener('mouseleave', () => {
      closeBtn.style.background = baseBg;
      closeBtn.style.color = '#7d8ba1';
    });
    const onCloseClick = e => {
      e.stopPropagation(); e.preventDefault();
      video.setAttribute('data-ldm-dismissed', '1');
      removeOverlay(video);
    };
    closeBtn._ldmOnClick = onCloseClick;
    closeBtn.addEventListener('click', onCloseClick);

    wrapper.appendChild(badge);
    wrapper.appendChild(btn);
    wrapper.appendChild(closeBtn);
    makeDraggable(video, wrapper, badge);

    if (kindLbl) {
      // Streams are often only sniffed once playback starts, so the tag is
      // re-checked on play and whenever the pointer comes to the button.
      const refreshKind = (rescan) => {
        if (video._ldmBtn !== wrapper) return;
        streamKind(video, k => { kindLbl.textContent = k; positionOverlay(video, wrapper); }, rescan === true);
      };
      kindLbl.textContent = '…';
      video._ldmRefreshKind = refreshKind;
      wrapper.addEventListener('pointerenter', () => refreshKind(true));
      if (!video._ldmKindTracked) {
        video._ldmKindTracked = true;
        ['loadedmetadata', 'playing'].forEach(function(t) {
          video.addEventListener(t, function() {
            if (video._ldmRefreshKind) video._ldmRefreshKind();
          }, { passive: true });
        });
      }
    }

    // Isolate from page CSS (e.g. bunkr rules that override flex-row layout).
    var host = document.createElement('div');
    host.setAttribute('data-ldm-host', LDM_INSTANCE);
    host.attachShadow({ mode: 'open' }).appendChild(wrapper);
    applyButtonsShown(host);
    document.body.appendChild(host);
    video._ldmIsYT = isYT;

    positionOverlay(video, wrapper);
    video._ldmBtn  = wrapper;
    video._ldmHost = host;
    if (video._ldmRefreshKind) video._ldmRefreshKind();
    _ldmActiveOverlays.push({ host: host, video: video });
  }

  // IDM-style: the overlay can be dragged off whatever part of the player it
  // covers (seek bar, captions, the site's own buttons). Any part of it is a
  // handle; a press only turns into a drag past a few pixels, so ordinary
  // clicks on Capture / × behave exactly as before.
  function makeDraggable(video, wrapper, handle) {
    var DRAG_SLOP = 4;
    var start = null;
    var dragging = false;
    var suppressClick = false;
    wrapper._ldmSuppressing = function() { return suppressClick; };   // for early.js

    wrapper.addEventListener('pointerdown', function(e) {
      if (e.button !== 0) return;
      // Players toggle play/pause on press; the overlay isn't part of them.
      e.stopPropagation();
      start = {
        id: e.pointerId, x: e.clientX, y: e.clientY,
        left: parseFloat(wrapper.style.left) || 0,
        top:  parseFloat(wrapper.style.top)  || 0,
      };
      dragging = false;
      // Follow the press on window, not the wrapper: the overlay is ~30px
      // tall, so a quick flick leaves it before the slop is crossed and the
      // wrapper would never see the moves that start the drag — or the
      // release, leaving a press stuck open.
      window.addEventListener('pointermove', onMove, true);
      window.addEventListener('pointerup', endDrag, true);
      window.addEventListener('pointercancel', endDrag, true);
    });
    wrapper.addEventListener('mousedown', function(e) { e.stopPropagation(); });

    function onMove(e) {
      if (!start || e.pointerId !== start.id) return;
      var dx = e.clientX - start.x, dy = e.clientY - start.y;
      if (!dragging) {
        if (Math.abs(dx) < DRAG_SLOP && Math.abs(dy) < DRAG_SLOP) return;
        dragging = true;
        video._ldmDragging = true;
        // Capture only once it's really a drag: capturing on press retargets
        // the click to the wrapper, which would swallow plain button clicks.
        try { wrapper.setPointerCapture(e.pointerId); } catch (_) {}
        handle.style.cursor = 'grabbing';
      }
      e.preventDefault();
      // Keep it on screen so it can't be dropped somewhere unreachable.
      var vw = document.documentElement.clientWidth  || window.innerWidth;
      var vh = document.documentElement.clientHeight || window.innerHeight;
      var left = Math.min(Math.max(start.left + dx, 0), vw - wrapper.offsetWidth);
      var top  = Math.min(Math.max(start.top  + dy, 0), vh - wrapper.offsetHeight);
      wrapper.style.left = left + 'px';
      wrapper.style.top  = top  + 'px';
    }

    function endDrag(e) {
      if (!start || e.pointerId !== start.id) return;
      window.removeEventListener('pointermove', onMove, true);
      window.removeEventListener('pointerup', endDrag, true);
      window.removeEventListener('pointercancel', endDrag, true);
      if (dragging) {
        try { wrapper.releasePointerCapture(e.pointerId); } catch (_) {}
        handle.style.cursor = 'grab';
        // Remember the spot relative to the video, so the reposition that
        // runs when it scrolls back into view keeps the user's placement.
        var r  = video.getBoundingClientRect();
        video._ldmDragOffset = {
          dx: (parseFloat(wrapper.style.left) || 0) - r.left,
          dy: (parseFloat(wrapper.style.top)  || 0) - r.top,
        };
        suppressClick = e.type === 'pointerup';
        // Not every drag ends in a click (released off the overlay), so don't
        // let a stale flag eat the next real one.
        setTimeout(function() { suppressClick = false; }, 0);
      }
      start = null;
      dragging = false;
      video._ldmDragging = false;
    }

    // The click that ends a drag must not also fire Capture or ×.
    wrapper.addEventListener('click', function(e) {
      if (!suppressClick) return;
      suppressClick = false;
      e.stopPropagation(); e.preventDefault();
    }, true);
  }

  function positionOverlay(video, wrapper) {
    const r = video.getBoundingClientRect();
    if (r.width < 100 || r.height < 60) { wrapper.style.display = 'none'; return; }
    wrapper.style.display = 'flex';
    const btnH   = wrapper.offsetHeight || 28;
    if (video._ldmDragOffset) {
      // Keep a dragged button fully on screen when its text gets longer.
      const vw = document.documentElement.clientWidth || window.innerWidth;
      const want = r.left + video._ldmDragOffset.dx;
      wrapper.style.left = `${Math.max(0, Math.min(want, vw - (wrapper.offsetWidth || 160)))}px`;
      wrapper.style.top  = `${r.top  + video._ldmDragOffset.dy}px`;
      return;
    }
    if (r.top > btnH + 4) {
      wrapper.style.top  = `${r.top - btnH - 4}px`;
    } else {
      wrapper.style.top  = `${r.top + 6}px`;
    }
    // Right-align to the video using the button's real width: the Download
    // button (with its stream tag) is wider than the old fixed 160px guess and
    // overhung the video's right edge.
    const btnW = wrapper.offsetWidth || 160;
    wrapper.style.left = `${Math.max(r.left, r.right - btnW - 6)}px`;
  }

  // Active overlay registry — used to purge hosts orphaned by SPA re-renders
  var _ldmActiveOverlays = [];

  function _cleanOrphanedOverlays() {
    _ldmActiveOverlays = _ldmActiveOverlays.filter(function(item) {
      if (!item.video.isConnected) {
        try { item.host.remove(); } catch(e) {}
        return false;
      }
      return true;
    });
  }

  function removeOverlay(video) {
    if (video._ldmHost) {
      video._ldmHost.remove();
      _ldmActiveOverlays = _ldmActiveOverlays.filter(function(item) { return item.video !== video; });
      delete video._ldmHost;
      delete video._ldmBtn;
      delete video._ldmRefreshKind;
    }
    if (!video.hasAttribute('data-ldm-dismissed')) {
      video.removeAttribute('data-ldm-overlay');
    }
  }

  // Track play events — associate video element with CDN entry at play time
  function fetchAndStoreCdnEntry(video) {
    chrome.runtime.sendMessage({ action: 'getSocialVideo' }, function(resp) {
      if (!chrome.runtime.lastError && resp && resp.entry) {
        video._ldmCdnEntry = resp.entry;
        if (video._ldmRefreshKind) video._ldmRefreshKind();
      }
    });
  }
  function attachPlayTracker(video) {
    if (video._ldmPlayTracked) return;
    video._ldmPlayTracked = true;
    // Already autoplaying — fetch CDN entry immediately
    if (!video.paused && !video.ended) {
      fetchAndStoreCdnEntry(video);
    }
    // Also track future play/playing events
    video.addEventListener('play',    function() { fetchAndStoreCdnEntry(video); }, { passive: true });
    video.addEventListener('playing', function() { fetchAndStoreCdnEntry(video); }, { passive: true });
  }

  // IntersectionObserver: with position:absolute the button scrolls with its
  // video naturally. We only need to CREATE on first entry and REPOSITION on
  // re-entry (layout shifts from lazy-load). On Facebook reel pages we ALSO
  // hide the button when its video drops out of view — reels are full-viewport
  // so stale buttons from prior reels otherwise stack on top of the active one.
  const videoVisibilityObserver = new IntersectionObserver(function(entries) {
    entries.forEach(function(entry) {
      const v = entry.target;
      v._ldmInView = entry.isIntersecting;
      if (entry.isIntersecting) {
        if (!v.hasAttribute('data-ldm-dismissed')) {
          setTimeout(function() {
            if (v.hasAttribute('data-ldm-overlay') && v._ldmBtn) {
              positionOverlay(v, v._ldmBtn);
              if (v._ldmHost) v._ldmHost.style.display = '';
            } else if (!v.hasAttribute('data-ldm-overlay')) {
              createOverlay(v);
              attachPlayTracker(v);
            }
          }, 200);
        }
      } else if (isFacebookVideoPage(window.location.href) && v._ldmHost) {
        v._ldmHost.style.display = 'none';
      }
    });
  }, { threshold: 0.8 });

  // Sites whose players keep the <video> inside shadow DOM, where a plain
  // querySelectorAll can't see it. The deep walk costs ~1 ms per pass on a
  // Reddit post (vs ~0.01 ms light-only), so it's limited to these sites.
  function usesShadowPlayers() { return isRedditPage(); }

  function attachToVideos() {
    if (isSuppressedPage(window.location.href)) return;
    _cleanOrphanedOverlays();
    var vids = usesShadowPlayers() ? allVideosDeep() : document.querySelectorAll('video');
    vids.forEach(function(v) {
      createOverlay(v);
      attachPlayTracker(v);
      if (!v._ldmVisibilityTracked) {
        v._ldmVisibilityTracked = true;
        videoVisibilityObserver.observe(v);
      }
      if (!v._ldmHoverTracked) {
        v._ldmHoverTracked = true;
        v.addEventListener('mouseenter', function() {
          window._ldmLastHoveredVideo = v;
        }, { passive: true });
      }
    });
  }

  // Debounce MutationObserver so React/SPA DOM bursts collapse into one call
  var _ldmAttachTimer = null;
  function _debouncedAttach() {
    clearTimeout(_ldmAttachTimer);
    _ldmAttachTimer = setTimeout(attachToVideos, 120);
  }

  new MutationObserver(_debouncedAttach).observe(
    document.body || document.documentElement,
    { childList: true, subtree: true }
  );

  // The page's MutationObserver doesn't see inside shadow roots, so a player
  // that builds its <video> after the post is on the page (Reddit) never
  // triggers a rescan. Re-check every 1.5 s while the tab is visible.
  if (usesShadowPlayers()) {
    setInterval(function() {
      if (document.visibilityState === 'visible') attachToVideos();
    }, 1500);
  }

  // SPA URL change detector. Facebook Reels swaps videos via pushState; on each
  // reel the URL updates to /reel/ID. Without this poll the FIRST reel can miss
  // its overlay (attachToVideos may have run while URL was still the suppressed
  // feed page), and stale overlays from prior reels stack on the active one.
  // Polling location.href is simpler than patching history from a content
  // script's isolated world (page-side references survive the patch).
  var _ldmLastUrl = window.location.href;
  setInterval(function() {
    if (window.location.href === _ldmLastUrl) return;
    _ldmLastUrl = window.location.href;
    if (window.location.hostname.includes('facebook.com')) {
      _ldmActiveOverlays.forEach(function(item) {
        try { item.host.remove(); } catch(e) {}
        try {
          item.video.removeAttribute('data-ldm-overlay');
          delete item.video._ldmHost;
          delete item.video._ldmBtn;
        } catch(e) {}
      });
      _ldmActiveOverlays = [];
    }
    setTimeout(attachToVideos, 300);
  }, 250);

  // Facebook reel backstop. The IntersectionObserver only fires when the
  // video crosses the 0.8 visibility threshold — if FB mounts the first reel's
  // <video> with size 0 and lays it out without re-crossing the threshold
  // (or never crosses it because of CSS transforms), createOverlay is never
  // re-attempted after its initial size-check bail-out. Poll once a second for
  // visible videos missing an overlay and attach one.
  setInterval(function() {
    if (!isFacebookVideoPage(window.location.href)) return;
    document.querySelectorAll('video').forEach(function(v) {
      if (v.hasAttribute('data-ldm-overlay')) return;
      if (v.hasAttribute('data-ldm-dismissed')) return;
      var r = v.getBoundingClientRect();
      if (r.width >= 120 && r.height >= 80) {
        createOverlay(v);
        attachPlayTracker(v);
      }
    });
  }, 1000);

  // ── Ghost-button cleanup ──────────────────────────────────────────────────
  // When the extension updates or reloads, Firefox kills the old content
  // script but leaves the buttons it drew: dead overlays whose × does nothing,
  // and whose data-ldm-overlay marker stops this copy from drawing a live one.
  // Clear both before attaching.
  function purgeStaleOverlays() {
    document.querySelectorAll('[data-ldm-host]').forEach(function(h) {
      if (h.getAttribute('data-ldm-host') !== LDM_INSTANCE) h.remove();
    });
    // Versions up to 3.1.10 didn't tag their hosts: a bare <div> under <body>
    // whose open shadow root holds our max-z-index wrapper with the LDM tag.
    Array.prototype.forEach.call(document.body ? document.body.children : [], function(h) {
      if (h.tagName !== 'DIV' || h.hasAttribute('data-ldm-host')) return;
      var root = h.shadowRoot || h.openOrClosedShadowRoot;
      var w = root && root.firstElementChild;
      if (w && w.style && w.style.zIndex === '2147483647' && /\bLDM\b/.test(w.textContent || '')) h.remove();
    });
    document.querySelectorAll('video[data-ldm-overlay]').forEach(function(v) {
      if (!v._ldmHost) v.removeAttribute('data-ldm-overlay');
    });
  }
  purgeStaleOverlays();

  // A video that's still in the DOM but not on screen in any real sense:
  // display:none / visibility:hidden ancestors, collapsed, or (YouTube) the
  // player kept alive after leaving the watch page.
  // How much of the video really shows through ancestors that clip overflow.
  // Instagram carousels keep the neighbouring slide's <video> laid out beside
  // the visible one inside an overflow:hidden track: its own rect looks fine,
  // but nothing of it is on screen, and its button floated beside the post.
  // Only ancestors in the video's containing-block chain clip it (CSS: an
  // absolutely positioned box escapes overflow of non-positioned ancestors).
  // YouTube's <body> is overflow:scroll with height 0 while ytd-app is
  // position:absolute — treating body as a clip hid every YouTube button (3.1.20).
  function clippedRect(v, r) {
    var left = r.left, top = r.top, right = r.right, bottom = r.bottom;
    var pos = getComputedStyle(v).position;        // position of the box being clipped
    // Step out of shadow roots to the host, so clipping by the page around a
    // shadow-DOM player (Reddit) still counts.
    function up(n) { return n.parentElement || (n.parentNode && n.parentNode.host) || null; }
    for (var el = up(v); el && el !== document.documentElement; el = up(el)) {
      var cs = getComputedStyle(el);
      var makesCB = cs.position !== 'static' || cs.transform !== 'none' ||
                    cs.filter !== 'none' || /paint|layout|strict|content/.test(cs.contain || '');
      var inChain = pos === 'absolute' ? makesCB
                  : pos === 'fixed'    ? (cs.transform !== 'none' || cs.filter !== 'none' || /paint|layout|strict|content/.test(cs.contain || ''))
                  : true;
      if (!inChain) continue;                       // this ancestor can't clip the box
      var clipX = cs.overflowX !== 'visible', clipY = cs.overflowY !== 'visible';
      if (clipX || clipY) {
        var pr = el.getBoundingClientRect();
        if (clipX) { left = Math.max(left, pr.left); right = Math.min(right, pr.right); }
        if (clipY) { top = Math.max(top, pr.top); bottom = Math.min(bottom, pr.bottom); }
        if (right - left <= 0 || bottom - top <= 0) return { width: 0, height: 0 };
      }
      pos = cs.position;                            // continue from this box's own positioning
    }
    return { width: right - left, height: bottom - top };
  }

  function videoShown(v) {
    var r = v.getBoundingClientRect();
    if (r.width < 100 || r.height < 60) return false;
    var c = clippedRect(v, r);
    if (c.width < r.width * 0.5 || c.height < 40) return false;
    if (v.checkVisibility && !v.checkVisibility({ visibilityProperty: true, checkVisibilityCSS: true })) return false;
    if (v._ldmIsYT && !isYouTubePage()) return false;
    // Facebook reels: the visibility observer hides buttons of reels that
    // scrolled away (they'd stack on the active one) — respect that.
    if (v._ldmInView === false && isFacebookVideoPage(window.location.href)) return false;
    return true;
  }

  // Keep every button matched to its video: re-place it after layout shifts
  // and SPA navigation, hide it while its video is hidden, and drop it once
  // the video is gone. If this script's extension context has died (Chrome
  // keeps orphaned scripts running), remove our buttons and stop.
  var _ldmSweep = setInterval(function() {
    var alive = false;
    try { alive = !!(chrome.runtime && chrome.runtime.id); } catch (e) {}
    if (!alive) {
      clearInterval(_ldmSweep);
      _ldmActiveOverlays.forEach(function(item) { try { item.host.remove(); } catch (e) {} });
      _ldmActiveOverlays = [];
      return;
    }
    _cleanOrphanedOverlays();
    repositionAll();
  }, 500);

  function repositionAll() {
    _ldmActiveOverlays.forEach(function(item) {
      var v = item.video, w = v._ldmBtn;
      if (!w || v._ldmDragging) return;
      if (!videoShown(v)) { item.host.style.display = 'none'; return; }
      item.host.style.display = '';
      positionOverlay(v, w);
    });
  }

  // Buttons are position:fixed, so they no longer ride along with the page:
  // follow every scroll (capture also catches inner scrollers such as reel
  // viewers) and resize, once per frame.
  var _ldmRepositionQueued = false;
  function queueReposition() {
    if (_ldmRepositionQueued || !_ldmActiveOverlays.length) return;
    _ldmRepositionQueued = true;
    requestAnimationFrame(function() {
      _ldmRepositionQueued = false;
      repositionAll();
    });
  }
  window.addEventListener('scroll', queueReposition, { capture: true, passive: true });
  window.addEventListener('resize', queueReposition, { passive: true });

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', attachToVideos);
  } else {
    attachToVideos();
  }

})();
