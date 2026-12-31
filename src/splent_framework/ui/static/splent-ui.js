// splent-ui.js: what every page of a SPLENT product can count on, served by
// the framework (splent_framework/ui) to every shell.
//
// data-confirm="Question" on a form asks before it is sent, and on a link or
// a button before it is followed or pressed. data-confirm-button names the
// button that goes ahead, data-confirm-title the question's title, and
// data-confirm-tone="danger" paints that button red. The question opens in
// Bootstrap's modal when the page has Bootstrap, else in a <dialog>.
//
// data-copy="text", or data-copy-target="id" (an element's value or text),
// on a button copies to the clipboard. The button says so for two seconds
// (data-copied-label, else "Copied"), in its tooltip when it has one, and a
// polite live region tells a screen reader.
//
// data-reveal on a password field adds a button after it that shows what
// was typed and hides it again (aria-pressed), so a long password need not
// be typed twice to be sure of it.
//
// data-submit-on-change on a field sends its form when the field changes
// (a filter, a colour). data-submit-on-blur on a text field edits a name in
// place: Enter leaves the field, and leaving it sends the form when the
// text changed and is not empty. Both send it as its submit button would,
// so data-confirm and data-busy still apply.
//
// SPLENT.fetch(url, options) is fetch with the page's CSRF token on a call
// to this site that changes something, a plain object as the body sent as
// JSON, and JSON asked for. SPLENT.json(url, options) answers the body, or
// throws an Error whose message is the server's own words (a problem's
// detail or title, an error or message field), else a general one. An
// answer that is not JSON, such as the login page, throws too.
//
// SPLENT.notify(text, tone) shows a notice in the corner that a screen
// reader reads too, gone after a few seconds or when closed. tone is
// success, danger, warning or info.
//
// data-busy on a submit button, or SPLENT.busy(button, true), marks it at
// work while the form is sent: disabled, aria-busy and a spinner, with the
// words of data-busy when it has some. A page the browser brings back from
// its history has it ready again.
//
// data-draft on a form keeps in this browser what is being written, for whoever
// is signed in, and offers it back when they return and it was not saved. Its
// value names the draft, else the address of the page does. A field with
// data-draft-skip is left out, as passwords, files and hidden ones are. The
// server says when it was saved (drafts.py): a form that is sent and answered
// with a redirect was, and one answered with a page was not.
(function () {
    'use strict';

    const script = document.currentScript;
    const TEXT = {
        confirm: script?.dataset.confirmDefault || 'Confirm',
        cancel: script?.dataset.cancel || 'Cancel',
        title: script?.dataset.title || 'Are you sure?',
        copied: script?.dataset.copied || 'Copied',
        copyFailed: script?.dataset.copyFailed || 'Could not copy',
        show: script?.dataset.revealShow || 'Show password',
        hide: script?.dataset.revealHide || 'Hide password',
        failed: script?.dataset.failed || 'Something went wrong. Try again.',
        close: script?.dataset.close || 'Close',
        draft: script?.dataset.draft || 'You left something unsaved here on {when}.',
        recover: script?.dataset.draftRecover || 'Recover it',
        discard: script?.dataset.draftDiscard || 'Discard it',
    };
    const CSRF = script?.dataset.csrf
        || document.querySelector('input[name="csrf_token"]')?.value || '';
    const asked = new WeakSet();

    function element(tag, className, text) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = text;
        return node;
    }

    function options(source) {
        return {
            question: source.dataset.confirm,
            title: source.dataset.confirmTitle || TEXT.title,
            button: source.dataset.confirmButton || TEXT.confirm,
            tone: source.dataset.confirmTone === 'danger' ? 'danger' : 'primary',
        };
    }

    // Bootstrap's modal, built once and filled for each question.
    let modal = null;
    function bootstrapModal() {
        if (modal) return modal;
        const root = element('div', 'modal fade');
        root.tabIndex = -1;
        root.setAttribute('aria-hidden', 'true');
        root.setAttribute('aria-labelledby', 'splent-confirm-title');
        const dialog = element('div', 'modal-dialog modal-dialog-centered');
        const content = element('div', 'modal-content');
        const header = element('div', 'modal-header');
        const title = element('h2', 'modal-title fs-5');
        title.id = 'splent-confirm-title';
        const close = element('button', 'btn-close');
        close.type = 'button';
        close.dataset.bsDismiss = 'modal';
        close.setAttribute('aria-label', TEXT.cancel);
        header.append(title, close);
        const body = element('div', 'modal-body');
        const footer = element('div', 'modal-footer');
        const cancel = element('button', 'btn btn-light', TEXT.cancel);
        cancel.type = 'button';
        cancel.dataset.bsDismiss = 'modal';
        const accept = element('button', 'btn');
        accept.type = 'button';
        footer.append(cancel, accept);
        content.append(header, body, footer);
        dialog.append(content);
        root.append(dialog);
        document.body.append(root);
        modal = { root, title, body, accept, instance: window.bootstrap.Modal.getOrCreateInstance(root) };
        return modal;
    }

    function ask(source) {
        const { question, title, button, tone } = options(source);
        return new Promise((resolve) => {
            if (window.bootstrap?.Modal) {
                const m = bootstrapModal();
                m.title.textContent = title;
                m.body.textContent = question;
                m.accept.textContent = button;
                m.accept.className = `btn btn-${tone}`;
                let answer = false;
                m.accept.onclick = () => { answer = true; m.instance.hide(); };
                m.root.addEventListener('hidden.bs.modal', () => resolve(answer), { once: true });
                m.root.addEventListener('shown.bs.modal', () => m.accept.focus(), { once: true });
                m.instance.show();
                return;
            }
            const dialog = element('dialog', 'splent-confirm');
            const form = element('form');
            form.method = 'dialog';
            form.append(element('h2', '', title), element('p', '', question));
            const cancel = element('button', '', TEXT.cancel);
            cancel.value = 'cancel';
            const accept = element('button', '', button);
            accept.value = 'accept';
            form.append(cancel, accept);
            dialog.append(form);
            document.body.append(dialog);
            dialog.addEventListener('close', () => {
                resolve(dialog.returnValue === 'accept');
                dialog.remove();
            }, { once: true });
            dialog.showModal();
            accept.focus();
        });
    }

    // A form: asked on submit, by the form's data-confirm or its submitter's.
    document.addEventListener('submit', async (event) => {
        const form = event.target;
        const submitter = event.submitter;
        const source = submitter?.dataset.confirm ? submitter : form.dataset?.confirm ? form : null;
        if (!source || asked.has(form)) {
            asked.delete(form);
            return;
        }
        event.preventDefault();
        event.stopImmediatePropagation();
        if (await ask(source)) {
            asked.add(form);
            form.requestSubmit(submitter && submitter.form === form ? submitter : undefined);
        }
    }, true);

    // A link, or a button outside a form: asked on click.
    document.addEventListener('click', async (event) => {
        const source = event.target.closest('a[data-confirm], button[data-confirm]:not([type="submit"])');
        if (!source || source.form || asked.has(source)) {
            if (source) asked.delete(source);
            return;
        }
        event.preventDefault();
        event.stopImmediatePropagation();
        if (await ask(source)) {
            asked.add(source);
            source.click();
        }
    }, true);

    // ── Copy to the clipboard ───────────────────────────────────────────

    let live = null;
    function announce(text) {
        if (!live) {
            live = element('div', 'visually-hidden');
            live.setAttribute('aria-live', 'polite');
            document.body.append(live);
        }
        live.textContent = '';
        setTimeout(() => { live.textContent = text; }, 50);
    }

    function textToCopy(button) {
        if (button.dataset.copy !== undefined) return button.dataset.copy;
        const target = document.getElementById(button.dataset.copyTarget);
        if (!target) return null;
        return 'value' in target && target.tagName !== 'BUTTON' ? target.value : target.textContent.trim();
    }

    function say(button, text) {
        const tooltip = window.bootstrap?.Tooltip?.getInstance(button);
        if (tooltip) {
            const original = button.getAttribute('data-bs-original-title') || button.title;
            tooltip.setContent({ '.tooltip-inner': text });
            setTimeout(() => tooltip.setContent({ '.tooltip-inner': original }), 2000);
        } else {
            // The words of the button, or its [data-copy-label] part when it
            // also holds an icon; an icon alone keeps still.
            const label = button.querySelector('[data-copy-label]')
                || (button.children.length === 0 ? button : null);
            if (label) {
                const original = label.textContent;
                label.textContent = text;
                setTimeout(() => { label.textContent = original; }, 2000);
            }
        }
        announce(text);
    }

    document.addEventListener('click', async (event) => {
        const button = event.target.closest('[data-copy], [data-copy-target]');
        if (!button) return;
        event.preventDefault();
        const text = textToCopy(button);
        if (text === null) return;
        try {
            await navigator.clipboard.writeText(text);
            say(button, button.dataset.copiedLabel || TEXT.copied);
        } catch (error) {
            say(button, TEXT.copyFailed);
        }
    });

    // ── Show a password ─────────────────────────────────────────────────

    function addReveal(field) {
        if (field.dataset.revealReady) return;
        field.dataset.revealReady = '1';
        const button = element('button', 'btn btn-link btn-sm px-0 splent-reveal', TEXT.show);
        button.type = 'button';
        button.setAttribute('aria-pressed', 'false');
        if (field.id) button.setAttribute('aria-controls', field.id);
        button.addEventListener('click', () => {
            const shown = field.type === 'text';
            field.type = shown ? 'password' : 'text';
            button.textContent = shown ? TEXT.show : TEXT.hide;
            button.setAttribute('aria-pressed', String(!shown));
        });
        // Right after the field, so a feedback after it still follows it.
        field.after(button);
    }

    document.querySelectorAll('input[type="password"][data-reveal]').forEach(addReveal);

    // ── Fields that send their form ─────────────────────────────────────

    document.addEventListener('change', (event) => {
        const field = event.target.closest?.('[data-submit-on-change]');
        if (field?.form) field.form.requestSubmit();
    });

    document.addEventListener('keydown', (event) => {
        const field = event.target.closest?.('[data-submit-on-blur]');
        if (!field || event.key !== 'Enter') return;
        event.preventDefault();
        field.blur();
    });

    document.addEventListener('focusout', (event) => {
        const field = event.target.closest?.('[data-submit-on-blur]');
        if (!field?.form) return;
        if (field.value.trim() && field.value !== field.defaultValue) field.form.requestSubmit();
    });

    // ── Calls to the server ─────────────────────────────────────────────

    const SAFE = new Set(['GET', 'HEAD', 'OPTIONS']);

    function isPlainObject(value) {
        return value !== null && typeof value === 'object'
            && Object.getPrototypeOf(value) === Object.prototype;
    }

    function splentFetch(url, init = {}) {
        const options = { ...init };
        const method = (options.method || 'GET').toUpperCase();
        const headers = new Headers(options.headers || {});
        if (!headers.has('Accept')) headers.set('Accept', 'application/json');
        const here = new URL(url, window.location.href).origin === window.location.origin;
        if (here && !SAFE.has(method) && CSRF && !headers.has('X-CSRFToken')) {
            headers.set('X-CSRFToken', CSRF);
        }
        if (isPlainObject(options.body)) {
            options.body = JSON.stringify(options.body);
            if (!headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
        }
        options.headers = headers;
        options.credentials = options.credentials || 'same-origin';
        return window.fetch(url, options);
    }

    function messageOf(body) {
        if (!body || typeof body !== 'object') return '';
        return body.detail || body.message || body.error || body.title || '';
    }

    async function json(url, init) {
        let response;
        try {
            response = await splentFetch(url, init);
        } catch (error) {
            throw new Error(TEXT.failed);
        }
        let body = null;
        let readable = true;
        try {
            const text = await response.text();
            if (text.trim()) body = JSON.parse(text);
        } catch (error) {
            readable = false;
        }
        // A page where JSON was asked for, such as the login a call is sent
        // to once the session ends, is not an answer to the call.
        if (!response.ok || !readable) {
            const failure = new Error(messageOf(body) || TEXT.failed);
            failure.status = response.status;
            failure.body = body;
            throw failure;
        }
        return body;
    }

    // ── A notice that comes and goes ────────────────────────────────────

    let notices = null;
    function noticeArea() {
        if (notices && document.body.contains(notices)) return notices;
        notices = element('div', 'splent-notices position-fixed bottom-0 end-0 p-3');
        notices.style.zIndex = '1090';
        notices.setAttribute('role', 'status');
        notices.setAttribute('aria-live', 'polite');
        document.body.append(notices);
        return notices;
    }

    function notify(text, tone = 'success') {
        const kind = ['success', 'danger', 'warning', 'info'].includes(tone) ? tone : 'info';
        const notice = element('div', `alert alert-${kind} alert-dismissible shadow-sm mb-2`, text);
        const close = element('button', 'btn-close');
        close.type = 'button';
        close.setAttribute('aria-label', TEXT.close);
        close.addEventListener('click', () => notice.remove());
        notice.append(close);
        noticeArea().append(notice);
        setTimeout(() => notice.remove(), kind === 'danger' ? 10000 : 5000);
        return notice;
    }

    // ── A button at work ────────────────────────────────────────────────

    const atWork = new WeakMap();

    function busy(button, on = true) {
        if (!button) return;
        if (on) {
            if (atWork.has(button)) return;
            atWork.set(button, Array.from(button.childNodes, (node) => node.cloneNode(true)));
            button.disabled = true;
            button.setAttribute('aria-busy', 'true');
            const spinner = element('span', 'spinner-border spinner-border-sm me-2');
            spinner.setAttribute('aria-hidden', 'true');
            if (button.dataset.busy) button.textContent = button.dataset.busy;
            button.prepend(spinner);
        } else {
            const original = atWork.get(button);
            if (!original) return;
            button.replaceChildren(...original);
            atWork.delete(button);
            button.disabled = false;
            button.removeAttribute('aria-busy');
        }
    }

    // After the confirmation's own listener: a form it held back is not sent.
    document.addEventListener('submit', (event) => {
        if (event.defaultPrevented) return;
        const button = event.submitter?.closest('[data-busy]')
            || event.target.querySelector('[type="submit"][data-busy]');
        if (button) setTimeout(() => busy(button, true), 0);
    });

    window.addEventListener('pageshow', (event) => {
        if (!event.persisted) return;
        document.querySelectorAll('[data-busy][aria-busy="true"]').forEach((button) => busy(button, false));
    });

    // Drafts. A browser that keeps nothing (a private window, a full store)
    // goes on without them.
    const DRAFTS = 'splent.draft:';
    const DRAFT_DAYS = 7;
    const owner = script?.dataset.owner || '';

    function store(work) {
        try { return work(window.localStorage); } catch { return null; }
    }

    function drafts() {
        return store((s) => Object.keys(s).filter((key) => key.startsWith(DRAFTS))) || [];
    }

    function readDraft(key) {
        try { return JSON.parse(store((s) => s.getItem(key))); } catch { return null; }
    }

    function tidyDrafts() {
        const done = (store(() => document.cookie) || '').split('; ').find((c) => c.startsWith('splent_draft_done='));
        const saved = done && decodeURIComponent(done.slice(done.indexOf('=') + 1));
        if (done) document.cookie = 'splent_draft_done=; Max-Age=0; Path=/; SameSite=Lax';
        const oldest = Date.now() - DRAFT_DAYS * 86400000;
        drafts().forEach((key) => {
            // Somebody else's are not left in a computer they share.
            const foreign = owner && !key.startsWith(`${DRAFTS}${owner}:`);
            const gone = saved === '*' || (saved && key === `${DRAFTS}${owner}:${saved}`);
            if (foreign || gone || !(readDraft(key)?.at > oldest)) store((s) => s.removeItem(key));
        });
    }

    function draftFields(form) {
        return Array.from(form.elements).filter((field) => field.name
            && !['hidden', 'password', 'file', 'submit', 'button', 'reset', 'image'].includes(field.type)
            && field.tagName !== 'FIELDSET' && !('draftSkip' in field.dataset));
    }

    function valueOf(field) {
        if (field.type === 'checkbox' || field.type === 'radio') return field.checked;
        if (field.type === 'select-multiple') return Array.from(field.options, (o) => o.selected);
        return field.value;
    }

    function setValue(field, value) {
        if (field.type === 'checkbox' || field.type === 'radio') field.checked = value;
        else if (field.type === 'select-multiple') Array.from(field.options).forEach((o, i) => { o.selected = Boolean(value[i]); });
        else field.value = value;
        field.dispatchEvent(new Event('input', { bubbles: true }));
        field.dispatchEvent(new Event('change', { bubbles: true }));
    }

    // Each field by its name, its own value when it is one of several, and its turn.
    function written(form) {
        const seen = {};
        return Object.fromEntries(draftFields(form).map((field) => {
            const name = ['checkbox', 'radio'].includes(field.type) ? `${field.name}=${field.value}` : field.name;
            seen[name] = (seen[name] || 0) + 1;
            return [`${name}#${seen[name]}`, valueOf(field)];
        }));
    }

    function recover(form, values) {
        const names = Object.keys(written(form));
        draftFields(form).forEach((field, i) => {
            if (names[i] in values) setValue(field, values[names[i]]);
        });
    }

    function offer(form, draft, key) {
        const bar = element('div', 'alert alert-info d-flex flex-wrap align-items-center gap-3 mb-4');
        bar.setAttribute('role', 'status');
        const when = new Date(draft.at).toLocaleString(document.documentElement.lang || undefined, { dateStyle: 'long', timeStyle: 'short' });
        const yes = element('button', 'btn btn-sm btn-primary', TEXT.recover);
        const no = element('button', 'btn btn-sm btn-outline-secondary', TEXT.discard);
        yes.type = no.type = 'button';
        yes.addEventListener('click', () => { bar.remove(); recover(form, draft.values); });
        no.addEventListener('click', () => {
            bar.remove();
            // What was typed since stays.
            if (readDraft(key)?.at === draft.at) store((s) => s.removeItem(key));
        });
        bar.append(element('span', 'flex-grow-1', TEXT.draft.replace('{when}', when)), yes, no);
        form.prepend(bar);
    }

    function keepDraft(form) {
        const name = form.dataset.draft || window.location.pathname;
        const key = `${DRAFTS}${owner}:${name}`;
        const before = JSON.stringify(written(form));
        const draft = readDraft(key);
        if (draft && JSON.stringify(draft.values) !== before) offer(form, draft, key);
        let waiting = 0;
        const save = () => {
            clearTimeout(waiting);
            waiting = 0;
            const values = written(form);
            store((s) => s.setItem(key, JSON.stringify({ at: Date.now(), values })));
        };
        form.addEventListener('input', () => {
            clearTimeout(waiting);
            waiting = setTimeout(save, 400);
        });
        window.addEventListener('pagehide', () => { if (waiting) save(); });
        form.addEventListener('submit', () => {
            save();
            let mark = form.querySelector('input[name="_draft"]');
            if (!mark) {
                mark = element('input');
                mark.type = 'hidden';
                mark.name = '_draft';
                form.append(mark);
            }
            mark.value = name;
        });
    }

    tidyDrafts();
    if (owner) document.querySelectorAll('form[data-draft]').forEach(keepDraft);

    window.SPLENT = Object.assign(window.SPLENT || {}, {
        fetch: splentFetch,
        json,
        notify,
        busy,
    });
}());
