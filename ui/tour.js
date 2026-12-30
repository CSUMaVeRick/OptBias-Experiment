// Coach marks use the live controls, without submitting answers.
function initializeChatTour(report) {
    let tour, pending, lastSeen;
    const viewport = window.visualViewport;
    const clamp = (value, low, high) => Math.max(low, Math.min(value, high));

    function openTour(replay = false) {
        const chat = document.querySelector('#dialogue');
        const question = document.querySelectorAll('#chat-history .interviewer:not(.support)');
        const composer = document.querySelector('#composer');
        const field = composer?.querySelector('textarea');
        if (tour || !chat || !question.length || !field || field.disabled || field.readOnly) return;
        const steps = [
            [question[question.length - 1], '先读助手的问题',
                '从自己的想法说起，没有真实的受骗经历也可以。'],
            [document.querySelector('#conversation-progress aside'), '跟着三个步骤走',
                '蓝色标出当前步骤。每一步都可以聊几轮，完成后会打勾。三步完成后，读完小结再继续。'],
            [composer, '写下回答，点击「发送」',
                '想到一点就可以先说。助手会根据你的回答接着问。'],
            [document.querySelector('#ask-help'), '想不出来时，点「提问」',
                '如果没看懂问题或一时没有思路，可以写下你的疑问，再点「提问」。'],
        ];
        if (steps.some(([target]) => !target?.getClientRects().length)) return;
        const savedScroll = chat.scrollTop;
        const previous = document.activeElement;
        const dialog = document.createElement('dialog');
        dialog.id = 'chat-tour';
        dialog.setAttribute('aria-labelledby', 'tour-title');
        dialog.setAttribute('aria-describedby', 'tour-description');
        dialog.innerHTML = `
            <div class="tour-spot" aria-hidden="true"></div>
            <div class="tour-card"><div class="tour-body">
                <div class="tour-top">
                    <div class="tour-position"><span class="tour-track" aria-hidden="true"></span><span id="tour-count"></span></div>
                    <button type="button" id="tour-skip">跳过</button>
                </div>
                <div aria-live="polite" aria-atomic="true">
                    <h2 id="tour-title"></h2>
                    <p id="tour-description"></p>
                </div>
                <div class="tour-actions">
                    <button type="button" id="tour-back">上一步</button>
                    <button type="button" id="tour-next" autofocus>下一步</button>
                </div>
            </div></div>`;
        const card = dialog.querySelector('.tour-card');
        const spot = dialog.querySelector('.tour-spot');
        const next = dialog.querySelector('#tour-next');
        const back = dialog.querySelector('#tour-back');
        const track = dialog.querySelector('.tour-track');
        for (const _ of steps) track.append(document.createElement('i'));
        let index = 0;
        let completed = false;
        let frame;
        function place() {
            if (!dialog.open) return;
            const target = steps[index][0];
            if (!target.isConnected) return dialog.close();
            // Bring the current question into the chat viewport without scrolling the whole page.
            const box = chat.contains(target) ? chat.getBoundingClientRect() : null;
            if (box) {
                const line = target.getBoundingClientRect();
                if (line.bottom > box.bottom || line.top < box.top)
                    chat.scrollTop += line.top - box.top - Math.max(0, (box.height - line.height) / 2);
            }
            const bounds = dialog.getBoundingClientRect();
            const width = bounds.width, height = bounds.height;
            const rect = target.getBoundingClientRect();
            const padding = target === composer ? 3 : 6;
            const x = Math.max(4, rect.left - bounds.left - padding);
            const y = Math.max(4, Math.max(rect.top, box?.top ?? rect.top) - bounds.top - padding);
            const right = Math.min(width - 4, rect.right - bounds.left + padding);
            const bottom = Math.min(height - 4, Math.min(rect.bottom, box?.bottom ?? rect.bottom) - bounds.top + padding);
            Object.assign(spot.style, {
                left: x + 'px', top: y + 'px', width: (right - x) + 'px', height: (bottom - y) + 'px',
                borderRadius: target.id === 'ask-help' ? '32px' : '17px',
            });
            const edge = 12, gap = 18;
            card.style.maxHeight = (height - edge * 2) + 'px';
            const w = card.offsetWidth, h = card.offsetHeight;
            const cx = (x + right) / 2, cy = (y + bottom) / 2;
            let left = clamp(cx - w / 2, edge, width - edge - w);
            let top = clamp(cy - h / 2, edge, height - edge - h);
            let side;
            if (x >= w + gap + edge && target.closest('#conversation-progress')) {
                side = 'left';
                left = x - w - gap;
            } else if (height - bottom >= h + gap + edge || height - bottom > y) {
                side = 'below';
                top = bottom + gap;
                card.style.maxHeight = Math.max(100, height - edge - top) + 'px';
            } else {
                side = 'above';
                card.style.maxHeight = Math.max(100, y - edge - gap) + 'px';
                top = Math.max(edge, y - gap - card.offsetHeight);
            }
            const tip = side === 'left' ? clamp(cy - top, 22, h - 22) : clamp(cx - left, 22, w - 22);
            card.style.left = left + 'px';
            card.style.top = top + 'px';
            card.style.setProperty('--tip', tip + 'px');
            card.dataset.side = side;
        }
        function reposition() {
            cancelAnimationFrame(frame);
            frame = requestAnimationFrame(place);
        }
        function show(indexToShow) {
            if (indexToShow >= steps.length) {
                completed = true;
                return dialog.close();
            }
            index = Math.max(0, indexToShow);
            const [, title, text] = steps[index];
            dialog.querySelector('#tour-title').textContent = title;
            dialog.querySelector('#tour-description').textContent = text;
            dialog.querySelector('#tour-count').textContent = (index + 1) + ' / ' + steps.length;
            [...track.children].forEach((part, i) => part.classList.toggle('lit', i <= index));
            back.hidden = index === 0;
            next.textContent = index === steps.length - 1 ? '完成' : '下一步';
            card.firstElementChild.scrollTop = 0;
            place();
            next.focus({preventScroll: true});
        }
        next.onclick = () => show(index + 1);
        back.onclick = () => show(index - 1);
        dialog.querySelector('#tour-skip').onclick = () => dialog.close();
        dialog.onkeydown = event => {
            if (event.key === 'ArrowLeft') show(index - 1);
            if (event.key === 'ArrowRight') show(index + 1);
        };
        const resize = new ResizeObserver(reposition);
        resize.observe(chat);
        resize.observe(composer);
        window.addEventListener('resize', reposition);
        viewport?.addEventListener('resize', reposition);
        dialog.onclose = () => {
            report(completed ? 'completed' : 'skipped');
            cancelAnimationFrame(frame);
            resize.disconnect();
            window.removeEventListener('resize', reposition);
            viewport?.removeEventListener('resize', reposition);
            dialog.remove();
            tour = null;
            chat.scrollTop = savedScroll;
            if (previous?.id === 'tour-replay') previous.focus({preventScroll: true});
            else if (matchMedia('(pointer: fine)').matches) field.focus({preventScroll: true});
        };
        tour = dialog;
        document.body.append(dialog);
        dialog.showModal();
        report(replay ? 'replayed' : 'opened');
        show(0);
    }

    document.addEventListener('click', event => {
        if (event.target.closest('#tour-replay')) openTour(true);
    });
    return (header, chat) => {
        if (tour && !chat) tour.close();
        if (!chat || pending || tour || header?.dataset.page !== 'task/0' ||
            !header.querySelector('#tour-replay') || chat.querySelector('.participant')) return;
        const key = 'optbias/chat-tour/' + header.dataset.session;
        if (lastSeen === key || sessionStorage.getItem(key)) return;
        pending = requestAnimationFrame(() => {
            pending = null;
            if (!chat.isConnected) return;
            openTour();
            if (tour) {
                lastSeen = key;
                sessionStorage.setItem(key, 'seen');
            }
        });
    };
}
