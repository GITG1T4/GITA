(function ()
{
    document.addEventListener("submit", function (event)
    {
        const form = event.target;
        const message = form.dataset ? form.dataset.confirm : "";
        if (!message)
        {
            return;
        }
        if (form.dataset.confirmed === "1")
        {
            delete form.dataset.confirmed;
            return;
        }
        event.preventDefault();
        event.stopImmediatePropagation();
        const submitter = event.submitter;
        SADialog.confirm(message).then(function (approved)
        {
            if (approved)
            {
                form.dataset.confirmed = "1";
                form.requestSubmit(submitter);
            }
        });
    }, true);

    document.addEventListener("click", function (event)
    {
        const toggleTrigger = event.target.closest("[data-toggle-hidden]");
        if (toggleTrigger)
        {
            const panel = document.getElementById(toggleTrigger.dataset.toggleHidden);
            if (panel)
            {
                panel.toggleAttribute("hidden");
                toggleTrigger.setAttribute("aria-expanded", String(!panel.hidden));
            }
            return;
        }
        const scrollTrigger = event.target.closest("[data-scroll-to]");
        if (scrollTrigger)
        {
            const destination = document.getElementById(scrollTrigger.dataset.scrollTo);
            if (destination)
            {
                destination.scrollIntoView({ behavior: "smooth" });
            }
        }
    });

    document.addEventListener("change", function (event)
    {
        const formId = event.target.dataset ? event.target.dataset.submitForm : "";
        const form = formId ? document.getElementById(formId) : null;
        if (form)
        {
            form.requestSubmit();
        }
    });
})();
