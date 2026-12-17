// GPCWindows editor page: registers GPC in Monaco and wires every language
// feature to Python over QWebChannel (gpcwindows/gui/editor.py EditorBridge).
// Highlighting comes from the compiler's lexer as semantic tokens; the tiny
// Monarch grammar below only paints the first frame and comments (D-028).
(function () {
  'use strict';
  const LANG = 'gpc';
  const WINDOW_LINES = 60;       // lines of context sent for hover/signature/actions
  const CHANGE_DEBOUNCE_MS = 250;
  let bridge = null;
  let editor = null;
  let legend = null;
  let staticItems = [];
  const userItems = {};          // uri -> completion items from the symbol table
  const models = {};             // uri -> model
  const timers = {};
  const semEmitter = new monaco.Emitter();

  function call(name, ...args) {
    return new Promise((resolve) => {
      bridge[name](...args, (r) => {
        try { resolve(r ? JSON.parse(r) : null); } catch (e) { resolve(null); }
      });
    });
  }

  function textWindow(model, line) {
    const from = Math.max(1, line - WINDOW_LINES);
    const to = Math.min(model.getLineCount(), line + 5);
    const text = model.getValueInRange(new monaco.Range(from, 1, to, model.getLineMaxColumn(to)));
    return { text, offset: from - 1 };
  }

  function registerLanguage(init) {
    monaco.languages.register({ id: LANG, extensions: ['.gpc'], aliases: ['GPC'] });
    monaco.languages.setMonarchTokensProvider(LANG, {
      keywords: init.keywords,
      tokenizer: {
        root: [
          [/[A-Za-z_]\w*/, { cases: { '@keywords': 'keyword', '@default': 'identifier' } }],
          [/0[xX][0-9A-Fa-f_]+|0[bB][01_]+|\d+(\.\d*)?([eE][+-]?\d+)?/, 'number'],
          [/"([^"\\]|\\.)*"/, 'string'],
          [/\/\/.*$/, 'comment'],
          [/\/\*/, 'comment', '@comment'],
        ],
        comment: [[/[^*]+/, 'comment'], [/\*\//, 'comment', '@pop'], [/\*/, 'comment']],
      },
    });
    monaco.languages.setLanguageConfiguration(LANG, {
      comments: { lineComment: '//', blockComment: ['/*', '*/'] },
      brackets: [['{', '}'], ['[', ']'], ['(', ')']],
      autoClosingPairs: [{ open: '{', close: '}' }, { open: '[', close: ']' }, { open: '(', close: ')' },
        { open: '"', close: '"', notIn: ['string'] }, { open: '/*', close: ' */', notIn: ['string'] }],
      surroundingPairs: [{ open: '{', close: '}' }, { open: '[', close: ']' }, { open: '(', close: ')' },
        { open: '"', close: '"' }],
      folding: { markers: { start: /^\s*\/\/\s*#?region\b/, end: /^\s*\/\/\s*#?endregion\b/ } },
      indentationRules: { increaseIndentPattern: /^.*\{[^}"']*$/, decreaseIndentPattern: /^\s*\}/ },
    });

    legend = { tokenTypes: init.tokenTypes, tokenModifiers: init.tokenModifiers };
    monaco.languages.registerDocumentSemanticTokensProvider(LANG, {
      onDidChange: semEmitter.event,
      getLegend: () => legend,
      provideDocumentSemanticTokens: async (model) => {
        // Giant scripts are lexed on the Python worker; don't ship megabytes per request.
        const big = model.getValueLength() > (init.semanticSyncLimit ?? Infinity);
        const data = big ? await call('semanticTokensBig', model.uri.toString(), model.getVersionId())
                         : await call('semanticTokens', model.uri.toString(), model.getVersionId(), model.getValue());
        return data ? { data: new Uint32Array(data) } : null;
      },
      releaseDocumentSemanticTokens: () => {},
    });

    const K = monaco.languages.CompletionItemKind;
    monaco.languages.registerCompletionItemProvider(LANG, {
      triggerCharacters: ['_'],
      provideCompletionItems: (model, pos) => {
        const w = model.getWordUntilPosition(pos);
        const range = new monaco.Range(pos.lineNumber, w.startColumn, pos.lineNumber, w.endColumn);
        const make = (it, user) => ({
          label: it.label, kind: K[it.kind] ?? K.Text, detail: it.detail,
          documentation: it.documentation ? { value: it.documentation } : undefined,
          insertText: it.insertText || it.label, range,
          insertTextRules: it.snippet ? monaco.languages.CompletionItemInsertTextRule.InsertAsSnippet : 0,
          sortText: (user ? '0' : it.kind === 'Snippet' ? '2' : '1') + it.label,
        });
        const items = (userItems[model.uri.toString()] || []).map((it) => make(it, true));
        for (const it of staticItems) items.push(make(it, false));
        return { suggestions: items };
      },
    });

    monaco.languages.registerHoverProvider(LANG, {
      provideHover: async (model, pos) => {
        const win = textWindow(model, pos.lineNumber);
        const r = await call('hover', model.uri.toString(), win.text, win.offset, pos.lineNumber, pos.column);
        if (!r) return null;
        return {
          contents: r.contents.map((v) => ({ value: v, isTrusted: false })),
          range: new monaco.Range(r.range[0], r.range[1], r.range[2], r.range[3]),
        };
      },
    });

    monaco.languages.registerSignatureHelpProvider(LANG, {
      signatureHelpTriggerCharacters: ['(', ','],
      signatureHelpRetriggerCharacters: [','],
      provideSignatureHelp: async (model, pos) => {
        const win = textWindow(model, pos.lineNumber);
        const r = await call('signature', model.uri.toString(), win.text, win.offset, pos.lineNumber, pos.column);
        if (!r) return null;
        return {
          value: {
            signatures: [{ label: r.label, documentation: { value: r.documentation || '' },
              parameters: r.parameters.map((p) => ({ label: p.label, documentation: { value: p.documentation } })) }],
            activeSignature: 0, activeParameter: r.activeParameter,
          },
          dispose: () => {},
        };
      },
    });

    monaco.languages.registerCodeActionProvider(LANG, {
      provideCodeActions: async (model, range) => {
        const line = range.startLineNumber;
        const win = textWindow(model, line);
        const acts = await call('codeActions', model.uri.toString(), win.text, win.offset, line, range.startColumn) || [];
        return {
          actions: acts.map((a) => ({
            title: a.title, kind: 'refactor.rewrite',
            edit: { edits: [{ resource: model.uri, versionId: undefined,
              textEdit: { range: new monaco.Range(a.range[0], a.range[1], a.range[2], a.range[3]), text: a.text } }] },
          })),
          dispose: () => {},
        };
      },
    }, { providedCodeActionKinds: ['refactor.rewrite'] });

    monaco.languages.registerDefinitionProvider(LANG, {
      provideDefinition: async (model, pos) => {
        const r = await call('definition', model.uri.toString(), pos.lineNumber, pos.column);
        return r ? { uri: model.uri, range: new monaco.Range(r[0], r[1], r[2], r[3]) } : null;
      },
    });
  }

  function sendChange(model) {
    const uri = model.uri.toString();
    clearTimeout(timers[uri]);
    timers[uri] = setTimeout(() => {
      delete timers[uri];
      if (!model.isDisposed()) bridge.changed(uri, model.getVersionId(), model.getValue());
    }, CHANGE_DEBOUNCE_MS);
  }

  function openModel(uri, text, select) {
    let model = models[uri];
    if (!model) {
      model = monaco.editor.createModel(text, LANG, monaco.Uri.parse(uri));
      models[uri] = model;
      model.onDidChangeContent(() => sendChange(model));
    }
    if (select) editor.setModel(model);
  }

  const commands = {
    open: (m) => openModel(m.uri, m.text, m.select !== false),
    select: (m) => { if (models[m.uri]) editor.setModel(models[m.uri]); editor.focus(); },
    close: (m) => {
      const model = models[m.uri];
      if (!model) return;
      delete models[m.uri];
      delete userItems[m.uri];
      if (editor.getModel() === model) editor.setModel(null);
      model.dispose();
    },
    markers: (m) => {
      const model = models[m.uri];
      if (model) monaco.editor.setModelMarkers(model, 'gpc', m.markers);
    },
    symbols: (m) => { userItems[m.uri] = m.items; },
    semanticChanged: () => semEmitter.fire(),
    theme: (m) => { monaco.editor.defineTheme('zl', m.data); monaco.editor.setTheme('zl'); },
    options: (m) => editor.updateOptions(m.options),
    insert: (m) => {
      const model = editor.getModel();
      if (!model) return;
      editor.focus();
      if (m.snippet) {
        editor.getContribution('snippetController2').insert(m.text);
      } else {
        const sel = editor.getSelection();
        editor.executeEdits('gpcwindows', [{ range: sel, text: m.text, forceMoveMarkers: true }]);
      }
      editor.pushUndoStop();
    },
    replaceAll: (m) => {
      const model = models[m.uri];
      if (!model) return;
      if (m.expect != null && model.getValue() !== m.expect) {
        bridge.log('warn', 'convert skipped: the script changed while converting; run it again');
        return;
      }
      editor.pushUndoStop();
      model.pushEditOperations([], [{ range: model.getFullModelRange(), text: m.text }], () => null);
      editor.pushUndoStop();
    },
    reveal: (m) => {
      if (m.uri && models[m.uri]) editor.setModel(models[m.uri]);
      editor.revealLineInCenter(m.line);
      editor.setPosition({ lineNumber: m.line, column: m.col || 1 });
      editor.focus();
    },
    focus: () => editor.focus(),
    action: (m) => { editor.focus(); const a = editor.getAction(m.id); if (a) a.run(); },
  };

  function onCommand(json) {
    let m;
    try { m = JSON.parse(json); } catch (e) { return; }
    const fn = commands[m.cmd];
    if (fn) {
      try { fn(m); } catch (e) { bridge.log('error', `${m.cmd}: ${e}`); }
    }
  }

  // Called from Python with runJavaScript (synchronous answers).
  window.zl = {
    text: (uri) => (models[uri] ? models[uri].getValue() : null),
    snapshot: () => JSON.stringify(Object.fromEntries(Object.entries(models).map(([u, m]) => [u, [m.getVersionId(), m.getValue()]]))),
    allTexts: () => JSON.stringify(Object.fromEntries(Object.entries(models).map(([u, m]) => [u, m.getValue()]))),
    cursor: () => { const p = editor.getPosition(); return p ? [p.lineNumber, p.column] : null; },
    current: () => (editor.getModel() ? editor.getModel().uri.toString() : null),
    ready: () => editor !== null,
  };

  new QWebChannel(qt.webChannelTransport, async (channel) => {
    bridge = channel.objects.bridge;
    const init = await call('init');
    registerLanguage(init);
    staticItems = init.completions;
    monaco.editor.defineTheme('zl', init.theme);
    editor = monaco.editor.create(document.getElementById('editor'), Object.assign({
      model: null, theme: 'zl', automaticLayout: true, 'semanticHighlighting.enabled': true,
      minimap: { enabled: true }, folding: true, showFoldingControls: 'mouseover', renderLineHighlight: 'all',
      bracketPairColorization: { enabled: true }, guides: { indentation: true, bracketPairs: true },
      matchBrackets: 'always', lightbulb: { enabled: 'on' }, fixedOverflowWidgets: true,
      scrollBeyondLastLine: false, smoothScrolling: true, tabSize: 4, insertSpaces: true,
      fontLigatures: false, suggest: { showWords: false },
    }, init.options));
    editor.onDidChangeCursorPosition((e) => bridge.cursorMoved(e.position.lineNumber, e.position.column));
    // Fallback only: app._AppKeys keeps these keys on the Qt side, so normally they never reach the page.
    // tests/gui checks each shortcut fires exactly once.
    const K = monaco.KeyMod, C = monaco.KeyCode;
    editor.addCommand(K.CtrlCmd | C.KeyS, () => bridge.shortcut('save'));
    editor.addCommand(K.CtrlCmd | C.KeyB, () => bridge.shortcut('compile'));
    editor.addCommand(K.CtrlCmd | C.Enter, () => bridge.shortcut('compile'));
    editor.addCommand(C.F5, () => bridge.shortcut('run'));
    editor.addCommand(K.Shift | C.F5, () => bridge.shortcut('stop'));
    bridge.command.connect(onCommand);
    bridge.ready();
  });
})();
