(function (root)
{
    const TARGET_PERCENT = 85;
    const DAY_MS = 86400000;
    const MEASURES = ['morning', 'noon', 'afternoon', 'night', 'night_same', 'ps', 'kendala', 'entered', 'left'];
    const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'Mei', 'Jun', 'Jul', 'Agu', 'Sep', 'Okt', 'Nov', 'Des'];
    const WEEKDAYS = ['Min', 'Sen', 'Sel', 'Rab', 'Kam', 'Jum', 'Sab'];
    const GRANULARITY_RANGES = { day: [1, 92], week: [14, 366], month: [45, 366] };

    function describe(values, digits = 0)
    {
        if (!values.length)
        {
            return { mean: null, modes: [], frequency: 0, count: 0 };
        }
        const counts = new Map();
        for (const value of values)
        {
            const key = Number(value.toFixed(digits));
            counts.set(key, (counts.get(key) || 0) + 1);
        }
        const frequency = Math.max(...counts.values());
        const modes = frequency > 1 ? [...counts].filter(([, count]) => count === frequency).map(([value]) => value).sort((a, b) => a - b) : [];
        return { mean: values.reduce((a, b) => a + b, 0) / values.length, modes, frequency, count: values.length };
    }

    function daily(totals)
    {
        return {
            re: describe(totals.map((total) => total.re)),
            ps: describe(totals.map((total) => total.ps)),
            ratio: describe(totals.filter((total) => total.re > 0).map((total) => total.ps / total.re * 100), 1)
        };
    }

    function ratioClass(ps, re)
    {
        if (!re)
        {
            return 're-rate-neutral';
        }
        return ps * 100 >= re * TARGET_PERCENT ? 're-rate-good' : 're-rate-bad';
    }

    function psNeeded(ps, re)
    {
        return Math.max(0, Math.ceil(re * TARGET_PERCENT / 100) - ps);
    }

    function emptyTotals()
    {
        const totals = { re: 0 };
        MEASURES.forEach((measure) => { totals[measure] = 0; });
        return totals;
    }

    function addTotals(target, row)
    {
        MEASURES.forEach((measure) => { target[measure] += Number(row[measure] || 0); });
        target.re = target.morning + target.noon + target.afternoon + target.night;
        return target;
    }

    function sum(rows)
    {
        return rows.reduce(addTotals, emptyTotals());
    }

    function toUtc(day)
    {
        return Date.parse(day + 'T00:00:00Z');
    }

    function shiftDay(day, offset)
    {
        return new Date(toUtc(day) + offset * DAY_MS).toISOString().slice(0, 10);
    }

    function dayCount(start, end)
    {
        return Math.round((toUtc(end) - toUtc(start)) / DAY_MS) + 1;
    }

    function weekdayOf(day)
    {
        return new Date(toUtc(day)).getUTCDay();
    }

    function bucketStart(day, granularity)
    {
        if (granularity === 'month')
        {
            return day.slice(0, 8) + '01';
        }
        return granularity === 'week' ? shiftDay(day, -((weekdayOf(day) + 6) % 7)) : day;
    }

    function shortDate(day)
    {
        return Number(day.slice(8)) + ' ' + MONTHS[Number(day.slice(5, 7)) - 1];
    }

    function rangeLabel(start, end)
    {
        if (start === end)
        {
            return shortDate(start);
        }
        return start.slice(0, 7) === end.slice(0, 7) ? Number(start.slice(8)) + '–' + shortDate(end) : shortDate(start) + '–' + shortDate(end);
    }

    function describeBucket(bucket, granularity)
    {
        const month = MONTHS[Number(bucket.start.slice(5, 7)) - 1];
        const year = bucket.start.slice(0, 4);
        if (granularity === 'day')
        {
            const weekday = WEEKDAYS[weekdayOf(bucket.start)];
            return { label: bucket.start.slice(8), note: weekday, title: weekday + ', ' + shortDate(bucket.start) + ' ' + year };
        }
        if (granularity === 'week')
        {
            return { label: shortDate(bucket.start), note: '', title: rangeLabel(bucket.start, bucket.end) + ' ' + bucket.end.slice(0, 4) };
        }
        return { label: month, note: year, title: rangeLabel(bucket.start, bucket.end) + ' ' + year };
    }

    function rollup(rows, start, end, granularity)
    {
        const buckets = [];
        const bucketByDay = new Map();
        for (let day = start; day <= end; day = shiftDay(day, 1))
        {
            const key = bucketStart(day, granularity);
            if (!buckets.length || buckets[buckets.length - 1].key !== key)
            {
                buckets.push({ key, start: day, end: day, totals: emptyTotals() });
            }
            const bucket = buckets[buckets.length - 1];
            bucket.end = day;
            bucketByDay.set(day, bucket);
        }
        rows.forEach((row) =>
        {
            const bucket = bucketByDay.get(row.day);
            if (bucket)
            {
                addTotals(bucket.totals, row);
            }
        });
        return buckets.map((bucket) => Object.assign(bucket, describeBucket(bucket, granularity)));
    }

    function sumBalances(rows)
    {
        return rows.reduce((total, row) => ({ saldo: total.saldo + row.saldo, other: total.other + row.other }), { saldo: 0, other: 0 });
    }

    function withBalances(buckets, closingBalance)
    {
        let balance = closingBalance;
        for (let index = buckets.length - 1; index >= 0; index -= 1)
        {
            const { totals } = buckets[index];
            totals.saldo = balance;
            balance += totals.left - totals.entered;
        }
        return buckets;
    }

    function availableGranularities(days)
    {
        return Object.keys(GRANULARITY_RANGES).filter((name) => days >= GRANULARITY_RANGES[name][0] && days <= GRANULARITY_RANGES[name][1]);
    }

    function defaultGranularity(days)
    {
        if (days <= 45)
        {
            return 'day';
        }
        return days <= 190 ? 'week' : 'month';
    }

    function niceScale(maximum, segments = 4)
    {
        const rough = Math.max(maximum, segments) / segments;
        const power = 10 ** Math.floor(Math.log10(rough));
        const step = [1, 2, 2.5, 5, 10].map((factor) => factor * power).find((value) => value >= rough && Number.isInteger(value));
        const count = Math.max(1, Math.ceil(maximum / step));
        return { maximum: step * count, ticks: Array.from({ length: count + 1 }, (_, index) => index * step) };
    }

    function presetRange(name, today)
    {
        const monthStart = today.slice(0, 8) + '01';
        const previousMonthEnd = shiftDay(monthStart, -1);
        const ranges = {
            today: [today, today],
            yesterday: [shiftDay(today, -1), shiftDay(today, -1)],
            week: [shiftDay(today, -6), today],
            days30: [shiftDay(today, -29), today],
            month: [monthStart, today],
            lastMonth: [previousMonthEnd.slice(0, 8) + '01', previousMonthEnd]
        };
        return ranges[name] || null;
    }

    const api = {
        TARGET_PERCENT, describe, daily, ratioClass, psNeeded, sum, dayCount, rollup, sumBalances, withBalances, shortDate,
        rangeLabel, availableGranularities, defaultGranularity, niceScale, presetRange
    };
    if (typeof module === 'object' && module.exports)
    {
        module.exports = api;
    }
    else
    {
        root.SAReTrendStats = api;
    }
})(typeof globalThis !== 'undefined' ? globalThis : this);
