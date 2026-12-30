function initializeSurvey() {
    const syncTour = initializeChatTour(action => {
        if (visit) reportEvent('record_tour', {session: visit.session, action});
    });
    const viewport = window.visualViewport;
    function fitChat() {
        const sheet = document.querySelector('.sheet:has(#interview)');
        if (!sheet) return;
        const height = (viewport?.height ?? innerHeight) - sheet.getBoundingClientRect().top - 16;
        sheet.style.setProperty('--chat-height', Math.max(300, height) + 'px');
        const chat = sheet.querySelector('#dialogue');
        if (chat && followReply) chat.scrollTop = chat.scrollHeight;
        const writing = sheet.querySelector('#writing-area:focus-within');
        if (writing) showWritingStep(writing);
    }
    viewport?.addEventListener('resize', fitChat);
    window.addEventListener('resize', fitChat);
    document.addEventListener('keydown', event => {
        if (event.key !== 'Enter' || event.isComposing || event.keyCode === 229 || event.shiftKey ||
            !event.target.matches('#composer textarea') || matchMedia('(pointer: coarse)').matches) return;
        const send = document.querySelector('#composer :is(#send, #continue)');
        if (!send) return;
        event.preventDefault();
        updateCounter();
        if (!event.repeat && !send.disabled) send.click();
    });
    function chooseRisk(event) {
        const el = event.target;
        if (!el.matches('.risk-rating input[type=range]')) return;
        el.dataset.answer = el.value;
        el.setAttribute('aria-valuetext', el.value);
        el.closest('.risk-rating').querySelector('output').value = el.value;
    }
    document.addEventListener('input', chooseRisk);
    document.addEventListener('click', chooseRisk);
    document.addEventListener('keydown', event => {
        if (event.key === 'Enter' || event.key === ' ') chooseRisk(event);
    });
    let visit, visibleSince, elapsed;
    function reportEvent(endpoint, record) {
        const url = new URL('gradio_api/run/' + endpoint, document.baseURI);
        const body = new Blob([JSON.stringify({data: [record]})], {type: 'application/json'});
        if (!navigator.sendBeacon(url, body)) fetch(url, {method: 'POST', body, keepalive: true}).catch(() => {});
    }
    function reportTime() {
        if (!visit) return;
        const ms = Math.round(elapsed + (visibleSince == null ? 0 : performance.now() - visibleSince));
        reportEvent('record_page_time', {...visit, ms});
    }
    function pauseTime() {
        if (visibleSince != null) elapsed += performance.now() - visibleSince;
        visibleSince = null;
        reportTime();
    }
    function resumeTime() {
        if (visit && !document.hidden && visibleSince == null) visibleSince = performance.now();
    }
    document.addEventListener('visibilitychange', () => document.hidden ? pauseTime() : resumeTime());
    window.addEventListener('pagehide', pauseTime);
    window.addEventListener('pageshow', resumeTime);
    setInterval(() => { if (visibleSince != null) reportTime(); }, 10000);
    document.addEventListener('change', event => {
        const row = event.target.closest('.rating-matrix tr[data-item]');
        if (!row) return;
        const value = event.target.value;
        row.querySelector('select').value = value;
        row.querySelectorAll('input').forEach(radio => radio.checked = radio.value === value);
    });
    let composing = false;
    function updateCounter() {
        const field = document.querySelector('#scenario-input textarea');
        const help = document.querySelector('.entry-help');
        if (!field || !help) return;
        const count = Array.from(field.value.replace(/[\p{White_Space}\u001c-\u001f]/gu, '')).length;
        const output = help.querySelector('output');
        const label = '已写 ' + count + ' 字';
        if (output.textContent !== label) output.textContent = label;
        const minimum = Number(help.dataset.min);
        const short = count < minimum;
        help.classList.toggle('ready', !short);
        const send = document.querySelector('#composer :is(#send, #continue)');
        if (send) {
            const hint = help.querySelector('#entry-hint');
            if (hint) {
                const message = count && short ? '还差 ' + (minimum - count) + ' 字' : '回答至少 ' + minimum + ' 字';
                if (hint.textContent !== message) hint.textContent = message;
            }
            const busy = field.disabled || field.readOnly || composing || !!document.querySelector('#answer-feedback [role=status]');
            send.toggleAttribute('disabled', busy || short);
            document.querySelector('#ask-help')?.toggleAttribute('disabled', busy || !count);
        }
    }
    document.addEventListener('input', event => {
        if (event.target.matches('#scenario-input textarea')) updateCounter();
    });
    for (const type of ['compositionstart', 'compositionend']) {
        document.addEventListener(type, event => {
            if (!event.target.matches('#composer textarea')) return;
            composing = type === 'compositionstart';
            updateCounter();
        });
    }
    let page, lastChat, lastWriting, lastAlert, followReply = true, readingPosition = 0, guideOpen = true;
    document.addEventListener('answer-sent', () => { followReply = true; }, true);
    document.addEventListener('toggle', event => {
        if (event.target.matches?.('#interview .scenario-guide')) guideOpen = event.target.open;
    }, true);
    document.addEventListener('scroll', event => {
        const chat = event.target;
        if (chat.id === 'dialogue') {
            readingPosition = chat.scrollTop;
            followReply = chat.scrollHeight - chat.clientHeight - readingPosition < 36;
        }
    }, true);
    function showWritingStep(area) {
        if (!area.isConnected) return;
        const active = area.querySelector('.writing-step.active');
        if (!active) {
            area.scrollTop = area.scrollHeight;
            return;
        }
        const overflow = active.getBoundingClientRect().bottom - area.getBoundingClientRect().bottom;
        if (overflow > 0 && active.offsetHeight <= area.clientHeight) area.scrollTop += overflow + 6;
    }
    const writingResize = new ResizeObserver(([entry]) => {
        const area = entry?.target.closest('#writing-area:focus-within');
        if (area) showWritingStep(area);
    });
    document.addEventListener('focusin', event => {
        if (event.target.matches('#writing-area #scenario-input textarea'))
            showWritingStep(event.target.closest('#writing-area'));
    });
    new MutationObserver(() => {
        updateCounter();
        const chat = document.querySelector('#dialogue');
        const writing = document.querySelector('#writing-area');
        const header = document.querySelector('.pagehead');
        const alert = document.querySelector('#answer-feedback [role=alert]');
        if (alert && alert !== lastAlert) {
            requestAnimationFrame(() => {
                const field = document.querySelector('#scenario-input textarea');
                if (!alert.isConnected || !field || field.disabled) return;
                // Gradio restores the value programmatically. Recalculate wrapping and height.
                field.dispatchEvent(new Event('input', {bubbles: true}));
                if (writing) showWritingStep(writing);
                if (matchMedia('(pointer: fine)').matches) field.focus({preventScroll: true});
            });
        }
        lastAlert = alert;
        if (writing !== lastWriting) writingResize.disconnect();
        if (writing && writing !== lastWriting) {
            composing = false;
            const composer = writing.querySelector('#composer');
            if (composer) writingResize.observe(composer);
            if (page !== header?.dataset.page) guideOpen = true;
            const guide = writing.querySelector('.scenario-guide');
            if (guide) guide.open = guideOpen;
            requestAnimationFrame(() => {
                fitChat();
                if (writing.querySelector('.writing-step.done')) {
                    showWritingStep(writing);
                    if (matchMedia('(pointer: fine)').matches)
                        writing.querySelector('#scenario-input textarea')?.focus({preventScroll: true});
                }
            });
        }
        lastWriting = writing;
        if (chat && chat !== lastChat) {
            composing = false;
            if (page !== header?.dataset.page) {
                guideOpen = true;
                followReply = !!chat.querySelector('.participant');
                readingPosition = 0;
            }
            const guide = chat.querySelector('.scenario-guide');
            if (guide) guide.open = guideOpen;
            lastChat = chat;
            requestAnimationFrame(() => {
                fitChat();
                chat.scrollTop = followReply ? chat.scrollHeight : readingPosition;
                const field = document.querySelector('#composer textarea');
                if (field && !field.disabled && !document.querySelector('#chat-tour[open]') && matchMedia('(pointer: fine)').matches)
                    field.focus({preventScroll: true});
            });
        }
        if (!chat) lastChat = null;
        if (chat && followReply) chat.scrollTop = chat.scrollHeight;
        if (header && page !== header.dataset.page) {
            reportTime();
            page = header.dataset.page;
            const bytes = crypto.getRandomValues(new Uint8Array(16));
            visit = {page, session: header.dataset.session,
                     visit: Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('')};
            elapsed = 0;
            visibleSince = null;
            resumeTime();
            reportTime();
            document.querySelectorAll('.number-item textarea, .number-item input').forEach(el => el.inputMode = 'numeric');
            window.scrollTo(0, 0);
            header.querySelector('h1')?.focus({preventScroll: true});
        }
        syncTour(header, chat);
    }).observe(document.body, {childList: true, subtree: true, attributeFilter: ['disabled', 'readonly']});
}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initializeSurvey);
else initializeSurvey();
