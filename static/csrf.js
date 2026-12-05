(function ()
{
    const tokenMeta = document.querySelector('meta[name="csrf-token"]');
    if (!tokenMeta)
    {
        return;
    }
    const csrfToken = tokenMeta.content;
    const unsafeMethods = new Set(["POST", "PUT", "PATCH", "DELETE"]);

    function attachTokenToForm(form)
    {
        if ((form.getAttribute("method") || "get").toUpperCase() !== "POST")
        {
            return;
        }
        let tokenInput = form.querySelector('input[name="csrf_token"]');
        if (!tokenInput)
        {
            tokenInput = document.createElement("input");
            tokenInput.type = "hidden";
            tokenInput.name = "csrf_token";
            form.appendChild(tokenInput);
        }
        if (!tokenInput.value)
        {
            tokenInput.value = csrfToken;
        }
    }

    function isSameOrigin(target)
    {
        try
        {
            return new URL(target, window.location.href).origin === window.location.origin;
        }
        catch (_)
        {
            return false;
        }
    }

    document.addEventListener("submit", function (event)
    {
        attachTokenToForm(event.target);
    }, true);

    document.addEventListener("DOMContentLoaded", function ()
    {
        document.querySelectorAll("form").forEach(attachTokenToForm);
    });

    const nativeFetch = window.fetch.bind(window);
    window.fetch = function (resource, options)
    {
        const requestOptions = options || {};
        const method = (requestOptions.method || (resource instanceof Request ? resource.method : "GET")).toUpperCase();
        const target = resource instanceof Request ? resource.url : String(resource);
        if (unsafeMethods.has(method) && isSameOrigin(target))
        {
            const headers = new Headers(requestOptions.headers || (resource instanceof Request ? resource.headers : undefined));
            if (!headers.has("X-CSRF-Token"))
            {
                headers.set("X-CSRF-Token", csrfToken);
            }
            return nativeFetch(resource, Object.assign({}, requestOptions, { headers: headers }));
        }
        return nativeFetch(resource, options);
    };
})();
