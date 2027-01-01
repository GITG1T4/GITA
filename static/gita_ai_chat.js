(function ()
{
    "use strict";
    const script = document.currentScript;
    if (!script || !window.jQuery || window.GITAChat)
    {
        return;
    }
    const endpointName = script.dataset.endpoint || "";
    const officeEnabled = script.dataset.office === "1";
    const openKey = "gita.ai.chat.open.v1";
    const answerPollMs = 1500;
    const taskPollMs = 4000;
    const taskPollLimitMs = 10 * 60 * 1000;
    let historyLoaded = false;
    let busy = false;

    function element(tag, className, text)
    {
        const node = document.createElement(tag);
        if (className)
        {
            node.className = className;
        }
        if (text !== undefined && text !== null)
        {
            node.textContent = String(text);
        }
        return node;
    }

    const root = element("aside", "gita-ai");
    root.setAttribute("aria-label", "GITA AI");
    const launcher = element("button", "gita-ai-launcher");
    launcher.type = "button";
    launcher.setAttribute("aria-controls", "gitaAiPanel");
    launcher.setAttribute("aria-expanded", "false");
    const launcherFace = element("span", "gita-ai-face");
    if (window.SAMascotAssets)
    {
        launcherFace.innerHTML = window.SAMascotAssets.face();
    }
    launcher.append(launcherFace, element("span", "gita-ai-launcher-label", "Tanya GITA"));

    const panel = element("section", "gita-ai-panel");
    panel.id = "gitaAiPanel";
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-label", "Percakapan GITA AI");
    panel.hidden = true;
    const header = element("header", "gita-ai-header");
    const heading = element("div");
    heading.append(element("strong", "", "GITA AI"), element("small", "", "AI lokal · data internal tidak keluar jaringan"));
    const closeButton = element("button", "gita-ai-close", "×");
    closeButton.type = "button";
    closeButton.setAttribute("aria-label", "Tutup GITA AI");
    header.append(heading, closeButton);
    const log = element("div", "gita-ai-log");
    log.setAttribute("aria-live", "polite");
    const status = element("p", "gita-ai-status");
    status.setAttribute("role", "status");
    const chips = element("div", "gita-ai-chips");
    const form = element("form", "gita-ai-form");
    const input = element("textarea");
    input.rows = 2;
    input.maxLength = 600;
    input.placeholder = "Tanya tentang halaman ini, fitur GITA, atau PS/RE hari ini…";
    input.setAttribute("aria-label", "Pertanyaan untuk GITA AI");
    const sendButton = element("button", "gita-ai-send", "Kirim");
    sendButton.type = "submit";
    form.append(input, sendButton);
    panel.append(header, log, status, chips, form);
    root.append(panel, launcher);
    document.body.append(root);

    function pageContext()
    {
        const filters = {};
        const fields = document.querySelectorAll("main select[name], main input[name], .page-shell select[name], .page-shell input[name]");
        for (const field of fields)
        {
            if (Object.keys(filters).length >= 12)
            {
                break;
            }
            const skipped = ["hidden", "password", "file", "checkbox", "radio", "submit"].includes(field.type) || field.name === "csrf_token" || root.contains(field);
            if (!skipped && field.value && !(field.name in filters))
            {
                filters[field.name] = String(field.value).slice(0, 80);
            }
        }
        const view = {};
        for (const name of ["transaction", "product", "crm_order_type", "order_category"])
        {
            const checked = Array.from(document.querySelectorAll(`input[type='checkbox'][name='${name}']:checked`), (box) => String(box.value).slice(0, 60)).slice(0, 8);
            if (checked.length)
            {
                view[name] = checked;
            }
        }
        const dateField = document.querySelector("input[name='date']");
        return {
            endpoint: endpointName,
            path: location.pathname,
            title: (document.querySelector("main h1, .page-shell h1")?.textContent || document.title).trim().slice(0, 120),
            date: dateField && /^\d{4}-\d{2}-\d{2}$/.test(dateField.value) ? dateField.value : "",
            filters: filters,
            view: Object.keys(view).length === 4 ? view : null
        };
    }

    function scrollToEnd()
    {
        log.scrollTop = log.scrollHeight;
    }

    function addUserBubble(text)
    {
        log.append(element("p", "gita-ai-bubble is-user", text));
        scrollToEnd();
    }

    function factsTable(facts)
    {
        const table = element("table", "gita-ai-facts");
        const body = element("tbody");
        for (const fact of facts)
        {
            const row = element("tr");
            row.append(element("th", "", fact.label), element("td", "", fact.value));
            body.append(row);
        }
        table.append(body);
        return table;
    }

    function list(items, className)
    {
        const node = element("ul", className);
        for (const item of items)
        {
            node.append(element("li", "", item));
        }
        return node;
    }

    function sourceList(sources)
    {
        const node = element("ul", "gita-ai-sources");
        for (const source of sources.slice(0, 4))
        {
            const item = element("li");
            if (source.kind === "halaman" && /^\/[\w\-/]*$/.test(source.path || ""))
            {
                const link = element("a", "", source.title);
                link.href = source.path;
                item.append(link);
            }
            else
            {
                item.textContent = source.title;
            }
            item.append(element("small", "", " · " + source.kind));
            node.append(item);
        }
        return node;
    }

    function taskLine(task)
    {
        const line = element("p", "gita-ai-task");
        line.dataset.task = task.id;
        line.append(element("strong", "", task.id), document.createTextNode(" · " + task.state + (task.blocker ? " · " + task.blocker : "")));
        if (officeEnabled)
        {
            const link = element("a", "", "Buka di Virtual Office");
            link.href = "/virtual-office#task=" + encodeURIComponent(task.id);
            line.append(document.createTextNode(" · "), link);
        }
        return line;
    }

    function renderAnswer(answer, bubble)
    {
        bubble.replaceChildren(element("p", "", answer.text || "Belum ada jawaban."));
        if (answer.facts && answer.facts.length)
        {
            bubble.append(element("h4", "", "Angka tervalidasi · " + (answer.scope || "")), factsTable(answer.facts));
        }
        if (answer.recommendations && answer.recommendations.length)
        {
            bubble.append(element("h4", "", "Rekomendasi"), list(answer.recommendations, "gita-ai-advice"));
        }
        if (answer.stos && answer.stos.length)
        {
            bubble.append(element("h4", "", "STO prioritas (gap · potensi)"), list(answer.stos.map(function (sto)
            {
                return sto.sto + " · " + sto.gap + " · " + sto.potential;
            }), "gita-ai-stos"));
        }
        if (answer.task)
        {
            bubble.append(taskLine(answer.task));
            if (answer.task.summary)
            {
                bubble.append(element("p", "gita-ai-summary", answer.task.summary));
            }
        }
        if (answer.evidence)
        {
            const evidence = answer.evidence;
            bubble.append(element("p", "gita-ai-evidence", "Sumber: " + evidence.source + " · " + evidence.date + " · snapshot " + evidence.snapshot + " · terbit " + evidence.published_at));
        }
        if (answer.sources && answer.sources.length)
        {
            bubble.append(element("h4", "", "Rujukan GITA"), sourceList(answer.sources));
        }
        if (answer.mode)
        {
            bubble.append(element("small", "gita-ai-mode", answer.mode === "AI_LOKAL" ? "Dijawab AI lokal" : "Jawaban deterministik"));
        }
        showFollowups(answer.followups || []);
        scrollToEnd();
    }

    function showFollowups(items)
    {
        chips.replaceChildren();
        for (const item of items.slice(0, 3))
        {
            const chip = element("button", "gita-ai-chip", item);
            chip.type = "button";
            chip.addEventListener("click", function ()
            {
                ask(item);
            });
            chips.append(chip);
        }
    }

    function errorText(xhr)
    {
        return (xhr.responseJSON && xhr.responseJSON.error) || "GITA AI sedang tidak tersedia. Coba lagi sebentar.";
    }

    function setBusy(value, text)
    {
        busy = value;
        sendButton.disabled = value;
        root.classList.toggle("is-thinking", value);
        status.textContent = text || "";
    }

    function followTask(job, bubble, startedAt)
    {
        window.setTimeout(function ()
        {
            jQuery.ajax({ url: "/ajax/gita-ai/chat/" + encodeURIComponent(job), dataType: "json" })
                .done(function (reply)
                {
                    renderAnswer(reply.answer || {}, bubble);
                    if (reply.answer && reply.answer.task && !reply.answer.task.done && Date.now() - startedAt < taskPollLimitMs)
                    {
                        followTask(job, bubble, startedAt);
                    }
                });
        }, taskPollMs);
    }

    function waitForAnswer(job, bubble)
    {
        jQuery.ajax({ url: "/ajax/gita-ai/chat/" + encodeURIComponent(job), dataType: "json" })
            .done(function (reply)
            {
                if (reply.state === "QUEUED" || reply.state === "RUNNING")
                {
                    window.setTimeout(function ()
                    {
                        waitForAnswer(job, bubble);
                    }, answerPollMs);
                    return;
                }
                setBusy(false);
                renderAnswer(reply.answer || {}, bubble);
                if (reply.answer && reply.answer.task && !reply.answer.task.done)
                {
                    followTask(job, bubble, Date.now());
                }
            })
            .fail(function (xhr)
            {
                setBusy(false);
                bubble.replaceChildren(element("p", "", errorText(xhr)));
            });
    }

    function ask(text)
    {
        const question = String(text || "").trim();
        if (busy || question.length < 2)
        {
            return;
        }
        addUserBubble(question);
        input.value = "";
        chips.replaceChildren();
        const bubble = element("div", "gita-ai-bubble is-gita");
        bubble.append(element("p", "gita-ai-typing", "GITA sedang menyiapkan jawaban…"));
        log.append(bubble);
        scrollToEnd();
        setBusy(true, "Diproses di AI lokal. Halaman tetap bisa dipakai.");
        jQuery.ajax({
            url: "/ajax/gita-ai/chat",
            method: "POST",
            contentType: "application/json",
            dataType: "json",
            data: JSON.stringify({ message: question, page: pageContext() })
        })
            .done(function (reply)
            {
                waitForAnswer(reply.job, bubble);
            })
            .fail(function (xhr)
            {
                setBusy(false);
                bubble.replaceChildren(element("p", "", errorText(xhr)));
            });
    }

    function loadHistory()
    {
        historyLoaded = true;
        jQuery.ajax({ url: "/ajax/gita-ai/history", dataType: "json" })
            .done(function (reply)
            {
                const turns = (reply.history || []).slice(-10);
                if (!turns.length)
                {
                    log.append(element("p", "gita-ai-bubble is-gita", "Halo! Saya GITA. Tanyakan fungsi halaman ini, fitur website/bot, atau minta analisis PS/RE hari ini."));
                }
                for (const turn of turns)
                {
                    log.append(element("p", "gita-ai-bubble " + (turn.speaker === "user" ? "is-user" : "is-gita is-history"), turn.content));
                }
                showFollowups(["Halaman ini untuk apa?", "Analisis PS/RE hari ini", "Fitur apa saja di bot GITA?"]);
                scrollToEnd();
            })
            .fail(function (xhr)
            {
                log.append(element("p", "gita-ai-bubble is-gita", errorText(xhr)));
            });
    }

    function setOpen(open)
    {
        panel.hidden = !open;
        launcher.setAttribute("aria-expanded", String(open));
        root.classList.toggle("is-open", open);
        try
        {
            sessionStorage.setItem(openKey, open ? "1" : "");
        }
        catch (_)
        {
        }
        if (open)
        {
            if (!historyLoaded)
            {
                loadHistory();
            }
            input.focus();
        }
    }

    launcher.addEventListener("click", function ()
    {
        setOpen(panel.hidden);
    });
    closeButton.addEventListener("click", function ()
    {
        setOpen(false);
        launcher.focus();
    });
    panel.addEventListener("keydown", function (event)
    {
        if (event.key === "Escape")
        {
            setOpen(false);
            launcher.focus();
        }
    });
    form.addEventListener("submit", function (event)
    {
        event.preventDefault();
        ask(input.value);
    });
    input.addEventListener("keydown", function (event)
    {
        if (event.key === "Enter" && !event.shiftKey)
        {
            event.preventDefault();
            ask(input.value);
        }
    });

    const petActions = document.querySelector("#saRoamingMenu .roaming-actions");
    if (petActions)
    {
        const petAsk = element("button", "", "Tanya GITA AI");
        petAsk.type = "button";
        petAsk.addEventListener("click", function ()
        {
            document.querySelector("#saRoamingMenu .roaming-close")?.click();
            setOpen(true);
        });
        petActions.prepend(petAsk);
    }

    try
    {
        if (sessionStorage.getItem(openKey) === "1")
        {
            setOpen(true);
        }
    }
    catch (_)
    {
    }
    window.GITAChat = { open: function () { setOpen(true); }, ask: ask };
})();
