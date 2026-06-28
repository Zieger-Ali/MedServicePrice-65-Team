import uuid
from datetime import datetime
from decimal import Decimal
from typing import Optional, Dict, Any
from pydantic import BaseModel, Field, ConfigDict


# =====================================================================
# RAW SERVICE SCHEMAS (For parser ingestion validation)
# =====================================================================

class RawServiceBase(BaseModel):
    raw_name: Optional[str] = Field(None, max_length=255, description="Service name exactly as scraped")
    raw_price: Optional[str] = Field(None, max_length=100, description="Raw price string (e.g. '15 000 тг')")
    currency: Optional[str] = Field(None, max_length=10, description="Scraped currency symbol/code")
    category: Optional[str] = Field(None, max_length=100, description="Scraped category or section")
    raw_payload: Optional[Dict[str, Any]] = Field(None, description="Full scraped JSON/HTML response context")


class RawServiceCreate(RawServiceBase):
    pass


class RawServiceResponse(RawServiceBase):
    id: int
    raw_clinic_id: int
    scraped_at: datetime

    model_config = ConfigDict(from_attributes=True)


# =====================================================================
# NORMALIZED SERVICE SCHEMAS (For clean, validated API data)
# =====================================================================

class ServiceBase(BaseModel):
    raw_name: str = Field(..., min_length=1, max_length=255, description="Original scraped name")
    norm_name: Optional[str] = Field(None, max_length=255, description="Standardized clinic service name")
    category: Optional[str] = Field(None, max_length=100, description="Standardized category name")
    price_kzt: Optional[Decimal] = Field(
        None,
        ge=Decimal('0.00'),
        decimal_places=2,
        description="Parsed price in KZT"
    )
    currency: str = Field(default="KZT", max_length=10, description="Target currency (always KZT for normalized)")
    duration_days: Optional[int] = Field(None, ge=0, description="Estimated duration in days to complete/receive results")
    parsed_at: datetime = Field(..., description="Timestamp when parser fetched this data")
    is_active: bool = Field(default=True, description="Whether this version is active and current")


class ServiceCreate(ServiceBase):
    clinic_id: uuid.UUID


class ServiceUpdate(BaseModel):
    norm_name: Optional[str] = Field(None, max_length=255)
    category: Optional[str] = Field(None, max_length=100)
    price_kzt: Optional[Decimal] = Field(None, ge=Decimal('0.00'), decimal_places=2)
    currency: Optional[str] = Field(None, max_length=10)
    duration_days: Optional[int] = Field(None, ge=0)
    parsed_at: Optional[datetime] = None
    is_active: Optional[bool] = None


class ServiceResponse(ServiceBase):
    id: uuid.UUID
    clinic_id: uuid.UUID
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
