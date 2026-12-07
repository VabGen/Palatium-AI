/**
 * EDMS stand capture (paste into DevTools on https://next.edo.iba/).
 *
 * Self-contained IIFE. No imports. Token only from localStorage.token.
 * Never logs Authorization or token values. Max 20 requests, pause >= 300 ms.
 *
 * Run: paste → confirm prompts → file download.
 * Tests: set globalThis.__EDMS_CAPTURE_NO_AUTO__ = true before eval, then
 * call globalThis.__EDMS_CAPTURE__.run(mocks).
 */
(function (root) {
  'use strict';

  var MAX_REQUESTS = 20;
  var PAUSE_MS = 300;
  var BODY_CAP = 512 * 1024;
  var UUID_RE =
    /^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-5][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}$/;

  /** method + path_template → allowed. Absolute URLs forbidden. */
  var ALLOWED = {
    'GET /api/employee/me': true,
    'GET /api/document/{docId}': true,
    'GET /api/full-search': true,
    'GET /api/document': true,
    'POST /api/employee/search': true,
    'GET /.well-known/jwks.json': true,
    'GET /api/.well-known/jwks.json': true,
    'GET /oauth2/jwks': true,
  };

  function sleep(ms, deps) {
    return new Promise(function (resolve) {
      (deps.setTimeout || setTimeout)(resolve, ms);
    });
  }

  function randomAlpha(n) {
    var alphabet = 'abcdefghijklmnopqrstuvwxyz0123456789';
    var out = '';
    for (var i = 0; i < n; i++) {
      out += alphabet.charAt(Math.floor(Math.random() * alphabet.length));
    }
    return out;
  }

  function randomUuidV4() {
    if (root.crypto && typeof root.crypto.randomUUID === 'function') {
      return root.crypto.randomUUID();
    }
    return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, function (c) {
      var r = (Math.random() * 16) | 0;
      var v = c === 'x' ? r : (r & 0x3) | 0x8;
      return v.toString(16);
    });
  }

  function assertRelativePath(path) {
    if (typeof path !== 'string' || !path.startsWith('/') || path.startsWith('//')) {
      throw new Error('EDMS capture: only same-origin relative paths allowed');
    }
    if (/^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(path)) {
      throw new Error('EDMS capture: absolute URL refused');
    }
  }

  function assertAllowed(method, pathTemplate) {
    var key = method + ' ' + pathTemplate;
    if (!ALLOWED[key]) {
      throw new Error('EDMS capture: method/path outside whitelist: ' + key);
    }
  }

  function pad2(n) {
    return n < 10 ? '0' + n : String(n);
  }

  function stampLocal(d) {
    return (
      d.getFullYear() +
      pad2(d.getMonth() + 1) +
      pad2(d.getDate()) +
      '-' +
      pad2(d.getHours()) +
      pad2(d.getMinutes())
    );
  }

  function b64urlJson(segment) {
    var padded = segment + '==='.slice((segment.length + 3) % 4);
    var b64 = padded.replace(/-/g, '+').replace(/_/g, '/');
    var json;
    if (typeof atob === 'function') {
      json = atob(b64);
    } else if (root.Buffer) {
      json = root.Buffer.from(b64, 'base64').toString('utf8');
    } else {
      throw new Error('no base64 decoder');
    }
    return JSON.parse(json);
  }

  function jwtProbe(token, meId, tokenId) {
    try {
      var parts = String(token).split('.');
      if (parts.length < 2) {
        return { decoded: false };
      }
      var header = b64urlJson(parts[0]);
      var payload = b64urlJson(parts[1]);
      var claimNames = Object.keys(payload).sort();
      var ttl = null;
      if (typeof payload.exp === 'number' && typeof payload.iat === 'number') {
        ttl = payload.exp - payload.iat;
      }
      var sub = typeof payload.sub === 'string' ? payload.sub : null;
      return {
        decoded: true,
        header: {
          alg: typeof header.alg === 'string' ? header.alg : null,
          kid: Object.prototype.hasOwnProperty.call(header, 'kid'),
          typ: typeof header.typ === 'string' ? header.typ : null,
        },
        claim_names: claimNames,
        ttl_seconds: ttl,
        me_id_matches_sub: meId != null && sub != null ? meId === sub : false,
        me_id_matches_tokenId:
          meId != null && tokenId != null && String(tokenId).length > 0
            ? meId === String(tokenId)
            : false,
      };
    } catch (_err) {
      return { decoded: false };
    }
  }

  function pickHeaders(headers) {
    var out = {};
    if (!headers || typeof headers.get !== 'function') {
      return out;
    }
    var ct = headers.get('content-type');
    if (ct) out['content-type'] = ct;
    var rid = headers.get('x-request-id');
    if (rid) out['x-request-id'] = rid;
    return out;
  }

  /**
   * @param {object} [deps]
   * @returns {Promise<object>} capture document (also triggers download when Blob available)
   */
  async function run(deps) {
    deps = deps || {};
    var ls = deps.localStorage || root.localStorage;
    var fetchFn = deps.fetch || root.fetch;
    var confirmFn = deps.confirm || root.confirm;
    var promptFn = deps.prompt || root.prompt;
    var log = deps.log || function () {
      // eslint-disable-next-line no-console
      console.log.apply(console, arguments);
    };
    var now = deps.now || function () {
      return new Date();
    };
    var origin = deps.origin || (root.location && root.location.origin) || '';

    if (!confirmFn('Записать ответы с ' + origin + '?')) {
      log('EDMS capture: cancelled at origin confirm');
      return { cancelled: true, reason: 'origin' };
    }

    var token = ls.getItem('token');
    if (!token || !String(token).trim()) {
      throw new Error(
        "EDMS capture: localStorage.token is empty. Open the SED page while logged in."
      );
    }
    token = String(token);

    var docId = promptFn('docId (UUID документа для GET /api/document/{id})');
    if (docId === null) {
      token = null;
      return { cancelled: true, reason: 'docId' };
    }
    docId = String(docId).trim();
    if (!UUID_RE.test(docId)) {
      token = null;
      throw new Error('EDMS capture: docId must be a UUID');
    }

    var query = promptFn('query (строка для full-search)');
    if (query === null) {
      token = null;
      return { cancelled: true, reason: 'query' };
    }
    query = String(query).trim();
    if (!query) {
      token = null;
      throw new Error('EDMS capture: query must be non-empty');
    }

    var lastName = promptFn('lastName (для POST /api/employee/search)');
    if (lastName === null) {
      token = null;
      return { cancelled: true, reason: 'lastName' };
    }
    lastName = String(lastName).trim();
    if (!lastName) {
      token = null;
      throw new Error('EDMS capture: lastName must be non-empty');
    }

    var plan = [
      'GET /api/employee/me',
      'GET /api/document/{docId}',
      'GET /api/full-search?search=<query>&docInArchive=BASE&page=0&size=5',
      'GET /api/full-search?search=<random>&docInArchive=BASE&page=0&size=5',
      'GET /api/full-search?search=<query>&docInArchive=ARCHIVE&page=0&size=5',
      'GET /api/full-search?search=<query>&docInArchive=ALL&page=0&size=5',
      'GET /api/full-search?search=<query>&docInArchive=true&page=0&size=5',
      'GET /api/full-search?search=<query>&docInArchive=false&page=0&size=5',
      'GET /api/document?page=0&size=5',
      'GET /api/document?page=0&size=5&full=true',
      'GET /api/document?page=0&size=5&full=false',
      'POST /api/employee/search',
      'GET /api/document/{randomUuid}',
      'GET /api/employee/me (no Authorization)',
      'GET /api/employee/me (Bearer invalid.invalid.invalid)',
      'GET /.well-known/jwks.json',
      'GET /api/.well-known/jwks.json',
      'GET /oauth2/jwks',
    ];
    log('EDMS capture planned requests:\n' + plan.join('\n'));
    if (!confirmFn('Выполнить ' + plan.length + ' запросов (бюджет ≤ ' + MAX_REQUESTS + ')?')) {
      token = null;
      return { cancelled: true, reason: 'plan' };
    }

    var requests = [];
    var notes = [];
    var fetchCount = 0;
    var skipFullSearchFollowups = false;

    async function exec(spec) {
      if (fetchCount >= MAX_REQUESTS) {
        throw new Error('EDMS capture: request budget exceeded');
      }
      assertAllowed(spec.method, spec.pathTemplate);
      assertRelativePath(spec.url.split('?')[0]);

      var headers = {};
      if (spec.auth === 'user') {
        headers.Authorization = 'Bearer ' + token;
        headers.Accept = 'application/json';
      } else if (spec.auth === 'invalid') {
        headers.Authorization = 'Bearer invalid.invalid.invalid';
        headers.Accept = 'application/json';
      } else if (spec.auth === 'none') {
        headers.Accept = 'application/json';
      }

      var init = { method: spec.method, headers: headers };
      if (spec.body !== undefined) {
        headers['Content-Type'] = 'application/json';
        init.body = JSON.stringify(spec.body);
      }

      fetchCount += 1;
      var response = await fetchFn(spec.url, init);
      var contentType = response.headers.get('content-type') || '';
      var rawText = await response.text();
      var body;
      if (rawText.length > BODY_CAP) {
        body = { body_too_large: true, bytes: rawText.length };
      } else if (contentType.indexOf('application/json') !== -1) {
        try {
          body = JSON.parse(rawText);
        } catch (_e) {
          body = rawText;
        }
      } else {
        body = rawText;
      }

      var entry = {
        name: spec.name,
        method: spec.method,
        path_template: spec.pathTemplate,
        status: response.status,
        content_type: contentType || null,
        headers: pickHeaders(response.headers),
        body: body,
      };
      requests.push(entry);
      log('EDMS capture #' + requests.length + ' ' + spec.method + ' ' + spec.pathTemplate + ' → ' + response.status);
      await sleep(PAUSE_MS, deps);
      return entry;
    }

    // 1
    var meEntry = await exec({
      name: 'employee_me',
      method: 'GET',
      pathTemplate: '/api/employee/me',
      url: '/api/employee/me',
      auth: 'user',
    });

    // 2
    await exec({
      name: 'document_get',
      method: 'GET',
      pathTemplate: '/api/document/{docId}',
      url: '/api/document/' + encodeURIComponent(docId),
      auth: 'user',
    });

    // 3
    var fs3 = await exec({
      name: 'full_search',
      method: 'GET',
      pathTemplate: '/api/full-search',
      url:
        '/api/full-search?search=' +
        encodeURIComponent(query) +
        '&docInArchive=BASE&page=0&size=5',
      auth: 'user',
    });
    if (fs3.status === 404 || fs3.status === 503) {
      skipFullSearchFollowups = true;
      notes.push('skipped: full-search unavailable');
    }

    if (!skipFullSearchFollowups) {
      var emptyQ = randomAlpha(24);
      await exec({
        name: 'full_search_empty',
        method: 'GET',
        pathTemplate: '/api/full-search',
        url:
          '/api/full-search?search=' +
          encodeURIComponent(emptyQ) +
          '&docInArchive=BASE&page=0&size=5',
        auth: 'user',
      });
      await exec({
        name: 'full_search_archive',
        method: 'GET',
        pathTemplate: '/api/full-search',
        url:
          '/api/full-search?search=' +
          encodeURIComponent(query) +
          '&docInArchive=ARCHIVE&page=0&size=5',
        auth: 'user',
      });
      await exec({
        name: 'full_search_all',
        method: 'GET',
        pathTemplate: '/api/full-search',
        url:
          '/api/full-search?search=' +
          encodeURIComponent(query) +
          '&docInArchive=ALL&page=0&size=5',
        auth: 'user',
      });
      await exec({
        name: 'full_search_doc_in_archive_true',
        method: 'GET',
        pathTemplate: '/api/full-search',
        url:
          '/api/full-search?search=' +
          encodeURIComponent(query) +
          '&docInArchive=true&page=0&size=5',
        auth: 'user',
      });
      await exec({
        name: 'full_search_doc_in_archive_false',
        method: 'GET',
        pathTemplate: '/api/full-search',
        url:
          '/api/full-search?search=' +
          encodeURIComponent(query) +
          '&docInArchive=false&page=0&size=5',
        auth: 'user',
      });
    }

    await exec({
      name: 'document_list',
      method: 'GET',
      pathTemplate: '/api/document',
      url: '/api/document?page=0&size=5',
      auth: 'user',
    });
    await exec({
      name: 'document_list_full_true',
      method: 'GET',
      pathTemplate: '/api/document',
      url: '/api/document?page=0&size=5&full=true',
      auth: 'user',
    });
    await exec({
      name: 'document_list_full_false',
      method: 'GET',
      pathTemplate: '/api/document',
      url: '/api/document?page=0&size=5&full=false',
      auth: 'user',
    });

    await exec({
      name: 'employee_search',
      method: 'POST',
      pathTemplate: '/api/employee/search',
      url: '/api/employee/search?page=0&size=5',
      auth: 'user',
      body: { lastName: lastName, active: true, fired: false },
    });

    await exec({
      name: 'document_404',
      method: 'GET',
      pathTemplate: '/api/document/{docId}',
      url: '/api/document/' + encodeURIComponent(randomUuidV4()),
      auth: 'user',
    });

    await exec({
      name: 'me_no_auth',
      method: 'GET',
      pathTemplate: '/api/employee/me',
      url: '/api/employee/me',
      auth: 'none',
    });

    await exec({
      name: 'me_bad_token',
      method: 'GET',
      pathTemplate: '/api/employee/me',
      url: '/api/employee/me',
      auth: 'invalid',
    });

    var jwksPaths = [
      { name: 'jwks_well_known', path: '/.well-known/jwks.json' },
      { name: 'jwks_api_well_known', path: '/api/.well-known/jwks.json' },
      { name: 'jwks_oauth2', path: '/oauth2/jwks' },
    ];
    for (var ji = 0; ji < jwksPaths.length; ji++) {
      try {
        await exec({
          name: jwksPaths[ji].name,
          method: 'GET',
          pathTemplate: jwksPaths[ji].path,
          url: jwksPaths[ji].path,
          auth: 'none',
        });
      } catch (jwksErr) {
        notes.push('jwks probe error: ' + jwksPaths[ji].path);
        requests.push({
          name: jwksPaths[ji].name,
          method: 'GET',
          path_template: jwksPaths[ji].path,
          status: null,
          content_type: null,
          headers: {},
          body: { error: 'probe_failed' },
        });
      }
    }

    var meId = null;
    if (meEntry && meEntry.body && typeof meEntry.body === 'object' && meEntry.body.id != null) {
      meId = String(meEntry.body.id);
    }
    var tokenId = null;
    try {
      tokenId = ls.getItem('tokenId');
    } catch (_e) {
      tokenId = null;
    }

    var capture = {
      _schema: 'edms_capture_v1',
      _stand_origin: origin,
      _recorded_at: now().toISOString(),
      _capture_inputs: { docId: docId, query: query, lastName: lastName },
      _notes: notes,
      jwt_probe: jwtProbe(token, meId, tokenId),
      requests: requests,
    };

    // Scrub before any serialization of download payload: never embed Authorization.
    var serialized = JSON.stringify(capture);
    if (/Bearer\s+\S{8,}/i.test(serialized) || /eyJ[\w-]+\.[\w-]+\.[\w-]+/.test(serialized)) {
      token = null;
      throw new Error('EDMS capture: refusing download — secret-like string in payload');
    }

    if (typeof deps.download === 'function') {
      deps.download(serialized, 'edms_capture_' + stampLocal(now()) + '.json');
    } else if (typeof Blob !== 'undefined' && root.document) {
      var blob = new Blob([serialized], { type: 'application/json' });
      var url = URL.createObjectURL(blob);
      var a = root.document.createElement('a');
      a.href = url;
      a.download = 'edms_capture_' + stampLocal(now()) + '.json';
      root.document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    }

    token = null;
    log(
      'EDMS capture done. requests=' +
        requests.length +
        ' statuses=' +
        requests
          .map(function (r, i) {
            return i + 1 + ':' + r.status;
          })
          .join(',')
    );
    return capture;
  }

  /** Throw if method/path not allowed — used by unit tests without full run. */
  function assertWhitelist(method, pathTemplate) {
    assertAllowed(method, pathTemplate);
  }

  root.__EDMS_CAPTURE__ = {
    run: run,
    assertWhitelist: assertWhitelist,
    ALLOWED: ALLOWED,
    MAX_REQUESTS: MAX_REQUESTS,
    PAUSE_MS: PAUSE_MS,
  };

  if (!root.__EDMS_CAPTURE_NO_AUTO__) {
    // Browser paste: start immediately. Tests set __EDMS_CAPTURE_NO_AUTO__ first.
    if (root.document && typeof root.fetch === 'function') {
      Promise.resolve()
        .then(function () {
          return run();
        })
        .catch(function (err) {
          // eslint-disable-next-line no-console
          console.error(String(err && err.message ? err.message : err));
        });
    }
  }
})(typeof globalThis !== 'undefined' ? globalThis : this);
