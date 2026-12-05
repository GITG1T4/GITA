"""Optional assignment instructions shared by Telegram message builders."""
from html import escape

def assignment_instruction_lines(assignment):
    lines=[]
    priority=str(assignment.get('priority') or '').strip().upper()
    if priority in {'HIGH','URGENT'}:
        symbol='\U0001f6a8' if priority=='URGENT' else '\u26a0\ufe0f'
        lines.append(f'{symbol} <b>Prioritas: {priority}</b>')
    note=str(assignment.get('note') or assignment.get('assignment_note') or '').strip()
    if note:lines.append('\U0001f4dd <b>Catatan Korlap:</b> '+escape(note))
    return lines
