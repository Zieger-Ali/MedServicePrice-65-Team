import uuid
from datetime import datetime
from typing import Optional, Dict, Any
from pydantic import BaseModel, Field, HttpUrl, ConfigDict


# =====================================================================
# RAW CLINIC SCHEMAS (For parser ingestion validation)
# =====================================================================

class RawClinicBase(BaseModel):
    name: Optional[str] = Field(None, max_length=255, description="Clinic name exactly as scraped")
    city: Optional[str] = Field(None, max_length=100, description="City where the clinic is located")
    address: Optional[str] = Field(None, max_length=500, description="Raw address string")
    phone: Optional[str] = Field(None, max_length=100, description="Raw phone numbers")
    working_hours: Optional[str] = Field(None, max_length=255, description="Raw working hours string")
    source_url: Optional[str] = Field(None, max_length=500, description="Scraping source URL")
    latitude: Optional[float] = Field(None, description="Clinic latitude")
    longitude: Optional[float] = Field(None, description="Clinic longitude")
    raw_payload: Optional[Dict[str, Any]] = Field(None, description="Full scraped JSON/HTML response context")


class RawClinicCreate(RawClinicBase):
    pass


class RawClinicResponse(RawClinicBase):
    id: int
    scraped_at: datetime

    model_config = ConfigDict(from_attributes=True)


# =====================================================================
# NORMALIZED CLINIC SCHEMAS (For clean, validated API data)
# =====================================================================

class ClinicBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=255, description="Normalized clinic name")
    city: str = Field(..., min_length=1, max_length=100, description="Normalized city name")
    address: Optional[str] = Field(None, max_length=500)
    phone: Optional[str] = Field(None, max_length=100)
    working_hours: Optional[str] = Field(None, max_length=255)
    source_url: str = Field(..., max_length=500, description="Scraped URL used as unique identifier")
    latitude: Optional[float] = Field(None, description="Clinic latitude")
    longitude: Optional[float] = Field(None, description="Clinic longitude")


class ClinicCreate(ClinicBase):
    pass


class ClinicUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    city: Optional[str] = Field(None, min_length=1, max_length=100)
    address: Optional[str] = Field(None, max_length=500)
    phone: Optional[str] = Field(None, max_length=100)
    working_hours: Optional[str] = Field(None, max_length=255)
    source_url: Optional[str] = Field(None, max_length=500)
    latitude: Optional[float] = Field(None)
    longitude: Optional[float] = Field(None)


class ClinicResponse(ClinicBase):
    id: uuid.UUID
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
