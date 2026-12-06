(function ()
{
    'use strict';

    const COORDINATE_PATTERN = /(-?\d{1,2}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)/;
    const TILE_URL = 'https://tile.openstreetmap.org/{z}/{x}/{y}.png';
    const TILE_ATTRIBUTION = '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>';
    const ORDER_ZOOM = 16;
    const mapsByElement = new WeakMap();

    function parseCoordinates(sources)
    {
        for (const source of sources)
        {
            const match = COORDINATE_PATTERN.exec(String(source || ''));
            if (!match)
            {
                continue;
            }
            const latitude = Number(match[1]);
            const longitude = Number(match[2]);
            if (Math.abs(latitude) <= 90 && Math.abs(longitude) <= 180)
            {
                return [latitude, longitude];
            }
        }
        return null;
    }

    function mapFor(element)
    {
        if (!mapsByElement.has(element))
        {
            const map = L.map(element, { scrollWheelZoom: false });
            L.tileLayer(TILE_URL, { maxZoom: 19, attribution: TILE_ATTRIBUTION }).addTo(map);
            const marker = L.circleMarker([0, 0], { radius: 8, color: '#ffffff', weight: 2, fillColor: '#C8202A', fillOpacity: 1 }).addTo(map);
            mapsByElement.set(element, { map, marker });
        }
        return mapsByElement.get(element);
    }

    function hide(element)
    {
        element.classList.remove('visible');
    }

    function show(element, ...sources)
    {
        const position = parseCoordinates(sources);
        if (!position || !window.L)
        {
            hide(element);
            return false;
        }
        element.classList.add('visible');
        const { map, marker } = mapFor(element);
        marker.setLatLng(position);
        requestAnimationFrame(() =>
        {
            map.invalidateSize();
            map.setView(position, ORDER_ZOOM);
        });
        return true;
    }

    window.OrderLocationMap = { show, hide };
})();
