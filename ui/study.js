function initializeSurvey() {
    const viewport = window.visualViewport;
    function fitChat() {
        const sheet = document.querySelector('.sheet:has(#dialogue)');
        if (!sheet) return;
        const height = (viewport?.height ?? innerHeight) - sheet.getBoundingClientRect().top - 16;
        sheet.style.setProperty('--chat-height', Math.max(300, height) + 'px');
        const chat = sheet.querySelector('#dialogue');
        if (followReply) chat.scrollTop = chat.scrollHeight;
    }
    viewport?.addEventListener('resize', fitChat);
    window.addEventListener('resize', fitChat);
    document.addEventListener('keydown', event => {
        if (event.key !== 'Enter' || event.isComposing || event.keyCode === 229 || event.shiftKey ||
            !event.target.matches('#composer textarea') || matchMedia('(pointer: coarse)').matches) return;
        const send = document.querySelector('#send');
        if (!send) return;
        event.preventDefault();
        if (!event.repeat && !send.inert && !send.disabled) send.click();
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
    function reportTime() {
        if (!visit) return;
        const ms = Math.round(elapsed + (visibleSince == null ? 0 : performance.now() - visibleSince));
        const url = new URL('gradio_api/run/record_page_time', document.baseURI);
        const body = new Blob([JSON.stringify({data: [{...visit, ms}]})], {type: 'application/json'});
        if (!navigator.sendBeacon(url, body)) fetch(url, {method: 'POST', body, keepalive: true}).catch(() => {});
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
    function updateCounter() {
        const field = document.querySelector('#scenario-input textarea');
        const help = document.querySelector('.entry-help');
        if (!field || !help) {
            document.querySelectorAll('.entry-too-short').forEach(button => {
                button.removeAttribute('inert');
                button.classList.remove('entry-too-short');
            });
            return;
        }
        const count = Array.from(field.value.replace(/[\p{White_Space}\u001c-\u001f]/gu, '')).length;
        const output = help.querySelector('output');
        const label = '已写 ' + count + ' 字';
        if (output.textContent !== label) output.textContent = label;
        const short = count < Number(help.dataset.min);
        help.classList.toggle('ready', !short);
        document.querySelectorAll('#continue,#send,#finish-scenario').forEach(button => {
            const blocked = button.id === 'send' ? count === 0 : short;
            button.toggleAttribute('inert', blocked);
            button.classList.toggle('entry-too-short', blocked);
        });
    }
    document.addEventListener('input', event => {
        if (event.target.matches('#scenario-input textarea')) updateCounter();
    });
    let page, lastChat, lastAlert, followReply = true, readingPosition = 0, guideOpen = true;
    document.addEventListener('answer-sent', () => { followReply = true; }, true);
    document.addEventListener('toggle', event => {
        if (event.target.matches?.('#dialogue .scenario-guide')) guideOpen = event.target.open;
    }, true);
    document.addEventListener('scroll', event => {
        const chat = event.target;
        if (chat.id === 'dialogue') {
            readingPosition = chat.scrollTop;
            followReply = chat.scrollHeight - chat.clientHeight - readingPosition < 36;
        }
    }, true);
    new MutationObserver(() => {
        updateCounter();
        const chat = document.querySelector('#dialogue');
        const header = document.querySelector('.pagehead');
        const alert = document.querySelector('#answer-feedback [role=alert]');
        if (alert && alert !== lastAlert) {
            requestAnimationFrame(() => {
                const field = document.querySelector('#scenario-input textarea');
                if (!alert.isConnected || !field || field.disabled) return;
                // Gradio restores the value programmatically. Recalculate wrapping and height.
                field.dispatchEvent(new Event('input', {bubbles: true}));
                if (matchMedia('(pointer: fine)').matches) field.focus({preventScroll: true});
            });
        }
        lastAlert = alert;
        if (chat && chat !== lastChat) {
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
                if (field && !field.disabled && matchMedia('(pointer: fine)').matches)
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
    }).observe(document.body, {childList: true, subtree: true});
}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initializeSurvey);
else initializeSurvey();
