"""Harmless, fictional first-run material; requires no model or peer."""
import base64
import struct
import zlib
from .core import new_draft, block, uid


def sample_draft():
    ident=uid()
    width,height=600,240
    pixels=[]
    for y in range(height):
        row=bytearray()
        for x in range(width):
            bed=30<y<205 and any(left<x<left+150 for left in (40,225,410))
            color=(104,141,115) if bed else (241,235,219)
            if bed and (x%37<5 or y%37<5):color=(143,169,131)
            row.extend(color)
        pixels.append(b'\x00'+row)
    def chunk(kind,data):return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data))
    png=b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',width,height,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(b''.join(pixels)))+chunk(b'IEND',b'')
    aside=block('note','A fictional aside: choose a picnic blanket another day.','Unrelated aside')
    aside['include']=False
    d=new_draft('A small garden, a useful conversation',[
        block('human','# Start with something small\nCould we turn an empty corner into a little herb garden?','Sample gardener'),
        block('ai','## Make room to begin\nChoose three herbs, give them a sunny spot, and label the pots. Keep the first version simple.\n\n> A small plan is easier to improve after you have tried it.\n\n| Herb | A simple use |\n| --- | --- |\n| Basil | A summer salad |\n| Mint | A cool drink |\n| Chives | A baked potato |','Fictional assistant'),
        aside,
        block('human','## A sketch to share\n![Three imagined garden beds](asset:'+ident+')\n\nThis illustration is part of the sample. Replace it with your own image or delete its line.','Sample gardener'),
        block('note','## Keep a little record\nA plain checklist is enough to start:\n\n```text\n[ ] Label the pots\n[ ] Check the soil\n[ ] Write down what grows\n```\n\n- Try one small change at a time.\n- Keep the useful part of the conversation.\n- Share only the edition you have reviewed.','Editorial note')],
        {'kind':'Fictional demo written for Braid; no real conversation, model call, or private workspace'})
    d.update(subtitle='A harmless demo you can edit, review, and export in a few minutes.',author='Your sample byline',
        introduction='This is a fictional conversation supplied with Braid. No model was called. Try excluding a passage, editing the public text, and previewing the finished page.',
        text_format='markdown',contents=True,description='A fictional garden conversation demonstrating human-directed Folio publishing.',
        assets={ident:{'mime':'image/png','data':base64.b64encode(png).decode()}},
        conclusion='Your next step: replace this sample with your own conversation. When you are ready to share context between two computers, return to Braid and add a rig.')
    return d
