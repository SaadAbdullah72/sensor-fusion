#ingestion/base.py
from abc import ABC, abstractmethod

from app.services.geocoding import reverse_geocode


class DuplicateObservationError(ValueError):
    """Raised specifically when an observation already exists for this sensor+file_path."""
    pass


class BaseIngestor(ABC):
    """Every sensor ingestor implements this same three-step interface."""

    @abstractmethod
    def parse(self, source_path: str):
        raise NotImplementedError

    @abstractmethod
    def georeference(self, parsed_data):
        raise NotImplementedError

    @abstractmethod
    def save(self, parsed_data, footprint, location_name, db_session):
        raise NotImplementedError

    def run(self, source_path: str, db_session):
        parsed = self.parse(source_path)

        footprint = self.georeference(parsed)

        centroid = footprint.centroid
        location_name = reverse_geocode(centroid.y, centroid.x)

        return self.save(
            parsed,
            footprint,
            location_name,
            db_session
        )