(function ()
{
    'use strict';

    const version = '20261231-2';
    const base = new URL('technician/', document.currentScript.src);
    const actions = ['idle', 'walk', 'walkl', 'wave', 'happy', 'jump', 'jumpl', 'drag', 'landing', 'ont', 'fiber', 'pole'];
    const ready = new Set();

    function url(name)
    {
        return `${new URL(name + '.webp', base).href}?v=${version}`;
    }

    function load(name)
    {
        const image = new Image();
        image.src = url(name);
        return image.decode().then(() => ready.add(name)).catch(() => undefined);
    }

    async function preload()
    {
        for (const name of actions)
        {
            await load(name);
        }
    }

    function show(sprite, action, direction)
    {
        const facing = direction === 'left' && (action === 'walk' || action === 'jump') ? action + 'l' : action;
        const name = ready.has(facing) ? facing : 'idle';
        if (sprite.dataset.sprite !== name)
        {
            sprite.dataset.sprite = name;
            sprite.style.backgroundImage = `url("${url(name)}")`;
        }
    }

    function pet()
    {
        return '<span class="sa-pet-lean" aria-hidden="true"><span class="sa-pet-body"><span class="sa-pet-sprite"></span></span></span>';
    }

    function face()
    {
        return `<img class="sa-pet-face" src="${url('face')}" width="40" height="40" alt="">`;
    }

    window.SAMascotAssets = { pet, face, show, preload };
})();
