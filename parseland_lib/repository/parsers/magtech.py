from parseland_lib.publisher.parsers.magtech import Magtech
from parseland_lib.publisher.parsers.magtech_data import MagtechRecord, MagtechTable, generic_abstract
from parseland_lib.repository.parsers.parser import RepositoryParser


class MagtechRepository(RepositoryParser):
    """Magtech's journal sites are harvested over OAI-PMH, so their pages come in as repository records ("pmh"), where
    no publisher parser runs: the byline is read by the publisher parsers here too, and nothing else changes (#4532)."""
    parser_name = "magtech"
    prefer_publisher_authors_over_generic = True

    def _reader(self):
        if not hasattr(self, "_reader_cache"):
            readers = (cls(self.soup) for cls in (Magtech, MagtechRecord, MagtechTable))
            self._reader_cache = next((r for r in readers if r.is_publisher_specific_parser()), None)
        return self._reader_cache

    def is_correct_parser(self):
        return self._reader() is not None

    def authors_found(self):
        return self.is_correct_parser()

    def parse(self):
        reader = self._reader()
        authors = reader.parse_authors() if isinstance(reader, Magtech) else reader._authors()
        if isinstance(reader, Magtech) and len(authors) > 1 and not any(a["labels"] for a in reader._bylines()[0][1]) \
                and len(authors[0]["affiliations"]) > 1:
            # several addresses and no label on anyone: that reader gives every author all of them; the page doesn't say
            authors = [{**a, "affiliations": []} for a in authors]
        return {"authors": authors, "abstract": generic_abstract(self.soup)}
