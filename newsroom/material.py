"""The evidence a local textual observation supplies, independently of its subject or outlet."""
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
import json


class Form(StrEnum):
    REFERENCE = 'reference'
    TITLE = 'title'
    EXCERPT = 'excerpt'
    FULL = 'full_text'
    ARCHIVE = 'archive_text'


def text_form(title, text, *, complete=False):
    if text and text.strip():
        if complete:
            return Form.FULL
        if text.strip() != (title or '').strip():
            return Form.EXCERPT
    return Form.TITLE if title and title.strip() else None


@dataclass(frozen=True)
class Material:
    source: str
    url: str | None
    item: str
    form: Form | None
    revision: str | None
    basis: str | None
    use: str | None
    rights_url: str | None

    @classmethod
    def from_row(cls, source, locator, row):
        title, text = row.get('title') or '', row.get('text') or ''
        declared = row.get('material')
        form = (Form.REFERENCE if declared == Form.REFERENCE else
                Form.ARCHIVE if declared == Form.ARCHIVE and text.strip() else
                text_form(title, text, complete=(declared == Form.FULL or row.get('body_complete') is True)))
        return cls(source=source, item=row.get('item_key') or 'occurrence:'+locator, url=row.get('url'),
                   form=form, revision=row.get('revision'), basis=row.get('evidence_basis'),
                   use=row.get('use_status'), rights_url=row.get('rights_url'))

    def read_status(self):
        if self.form not in (Form.FULL, Form.ARCHIVE):
            return 'no_retained_body'
        if not self.basis or self.item.startswith('occurrence:'):
            return 'unverified_binding'
        if (self.source == 'periodical:qiuwen' and self.use == 'CC-BY-SA-3.0'
                and self.rights_url == 'https://creativecommons.org/licenses/by-sa/3.0/'):
            return 'readable_locally'
        if self.use not in ('reference_only', 'CC BY 4.0') or not self.rights_url:
            return 'use_not_established'
        return 'readable_locally'

    def version(self, title, text, attribution):
        fields = ['material/1', self.source, self.item, self.url, self.revision, self.form, title, text,
                  attribution, self.basis, self.use, self.rights_url]
        return sha256(json.dumps(fields, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
