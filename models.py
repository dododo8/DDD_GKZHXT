from sqlalchemy import Column, Integer, String, DateTime, Boolean, Float, ForeignKey
from sqlalchemy.sql import func
from database import Base

# class Device(Base):
#     __tablename__ = "devices"
    
#     id = Column(Integer, primary_key=True, index=True)
#     name = Column(String, nullable=False)
#     device_type = Column(String, nullable=False)
#     status = Column(Boolean, default=True)
#     value = Column(Float, nullable=True)
#     created_at = Column(DateTime(timezone=True), server_default=func.now())
#     updated_at = Column(DateTime(timezone=True), onupdate=func.now())

class Module(Base):
    __tablename__ = "module"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=True)


class RegisterSnapshot(Base):
    __tablename__ = "register_snapshot"

    id = Column(Integer, primary_key=True, index=True)
    module_id = Column(Integer, ForeignKey("module.id"), nullable=False)
    recorded_at = Column(DateTime(timezone=True), nullable=False, index=True)
    reg_00 = Column(Integer, nullable=True)
    reg_01 = Column(Integer, nullable=True)
    reg_02 = Column(Integer, nullable=True)
    reg_03 = Column(Integer, nullable=True)
    reg_04 = Column(Integer, nullable=True)
    reg_05 = Column(Integer, nullable=True)
    reg_06 = Column(Integer, nullable=True)
    reg_07 = Column(Integer, nullable=True)
    reg_08 = Column(Integer, nullable=True)
    reg_09 = Column(Integer, nullable=True)
    reg_0a = Column(Integer, nullable=True)
    reg_0b = Column(Integer, nullable=True)
    reg_0c = Column(Integer, nullable=True)
    reg_0d = Column(Integer, nullable=True)
    reg_0e = Column(Integer, nullable=True)
    reg_0f = Column(Integer, nullable=True)

class WebUser(Base):
    __tablename__ = "web_user"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(64), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)


class ControlRegister(Base):
    __tablename__ = "control_register"

    id = Column(Integer, primary_key=True, index=True)
    module_id = Column(Integer, ForeignKey("module.id"), nullable=False, unique=True)
    reg_0a = Column(Integer, nullable=True, default=0)
    reg_0b = Column(Integer, nullable=True, default=0)
    reg_0c = Column(Integer, nullable=True, default=0)
    reg_0d = Column(Integer, nullable=True, default=0)
    reg_0e = Column(Integer, nullable=True, default=0)
    reg_0f = Column(Integer, nullable=True, default=0)
 