"""Reglas de calendario: días hábiles, día del aviso y plazo de la ventana."""
from datetime import date, datetime, timedelta

WEEKDAYS = {"lunes": 0, "martes": 1, "miercoles": 2, "miércoles": 2, "jueves": 3, "viernes": 4}


def now_local(tz_name):
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(tz_name)).replace(tzinfo=None)
    except Exception:
        return datetime.now()


def is_business_day(d):
    """Lunes a viernes. Los festivos no se consideran."""
    return d.weekday() < 5


def next_business_day(d):
    d = d + timedelta(days=1)
    while not is_business_day(d):
        d += timedelta(days=1)
    return d


def add_business_days(d, n):
    for _ in range(n):
        d = next_business_day(d)
    return d


def is_cycle_month(d, settings):
    return (d.month - settings.ciclo_mes_inicio) % settings.ciclo_meses == 0


def notice_date(year, month, settings):
    """Día del aviso en un mes de ciclo. Si cae en fin de semana, se recorre
    al siguiente día hábil."""
    regla = settings.aviso_regla
    d = date(year, month, 1)
    if regla.startswith("primer_") and regla[len("primer_"):] in WEEKDAYS:
        target = WEEKDAYS[regla[len("primer_"):]]
        while d.weekday() != target:
            d += timedelta(days=1)
    if not is_business_day(d):
        d = next_business_day(d)
    return d


def cycle_id(d):
    return d.strftime("%Y-%m")


def notice_due(today, settings, last_cycle_id):
    """¿Toca enviar aviso hoy? También recupera un aviso perdido (por ejemplo,
    si el scenario no corrió el martes) mientras siga siendo el mes del ciclo."""
    if not is_cycle_month(today, settings):
        return False
    if cycle_id(today) == last_cycle_id:
        return False
    return today >= notice_date(today.year, today.month, settings)


def next_notice(today, settings, last_cycle_id=None):
    """Fecha del próximo aviso, para mostrarla en la webapp. Omite el ciclo que
    ya se hizo: puede cerrarse el mismo día del aviso."""
    y, m = today.year, today.month
    for _ in range(24):
        if is_cycle_month(date(y, m, 1), settings):
            d = notice_date(y, m, settings)
            if d >= today and cycle_id(d) != last_cycle_id:
                return d
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return None
