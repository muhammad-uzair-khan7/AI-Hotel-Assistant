from sqlalchemy import create_engine, Column, Integer, String, DateTime, Boolean, ForeignKey
from sqlalchemy.orm import declarative_base
from sqlalchemy.orm import sessionmaker, Session
import datetime as dt

Base = declarative_base()

DATABASE_URL = "sqlite:///./booking_system.db"
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
sessionlocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

class Guest(Base):
    __tablename__ = "guests"
    guest_id = Column(Integer, primary_key=True, index=True)
    first_name = Column(String, index=True)
    last_name = Column(String, index=True)
    email = Column(String, index=True)

class Room(Base):
    __tablename__ = "rooms"
    room_number = Column(Integer, primary_key=True, index=True, autoincrement=True)
    room_type = Column(String, index=True)

class Booking(Base):
    __tablename__ = "bookings"
    id = Column(Integer, primary_key=True, index=True)
    guest_id = Column(Integer, ForeignKey("guests.guest_id"), index=True)
    room_number = Column(Integer, ForeignKey("rooms.room_number"))
    cancelled = Column(Boolean, index=True, default=False)
    check_in_date = Column(DateTime, index=True)
    check_out_date = Column(DateTime, index=True)

def init_db():
    Base.metadata.create_all(bind=engine)

def get_db():
    db : Session = sessionlocal()
    try:
        yield db
    finally:
        db.close()