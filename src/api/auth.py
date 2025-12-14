from datetime import datetime, timedelta
import os
from typing import Optional
from fastapi import APIRouter, HTTPException, Depends, status
from pydantic import BaseModel
from sqlalchemy import Column, Integer, String, DateTime
from sqlalchemy import create_engine
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, Session
from passlib.context import CryptContext
import jwt
from cryptography.fernet import Fernet

Base = declarative_base()
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
SECRET_KEY = os.getenv('JWT_SECRET', 'dev_secret')
FERNET_KEY = os.getenv('FERNET_KEY') or Fernet.generate_key().decode('utf-8')
fernet = Fernet(FERNET_KEY.encode())

DB_URL = os.getenv('AUTH_DB', 'sqlite:///users.db')
engine = create_engine(DB_URL, connect_args={"check_same_thread": False} if DB_URL.startswith('sqlite') else {})
SessionLocal = sessionmaker(bind=engine)


class User(Base):
    __tablename__ = 'users'
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True)
    pw_hash = Column(String)
    encrypted_api_key = Column(String, nullable=True)
    quota_remaining = Column(Integer, default=1000)
    created_at = Column(DateTime, default=datetime.utcnow)


Base.metadata.create_all(bind=engine)


class SignupRequest(BaseModel):
    username: str
    password: str


class LoginRequest(BaseModel):
    username: str
    password: str


router = APIRouter()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def create_user(db: Session, username: str, password: str):
    hashed = pwd_context.hash(password)
    user = User(username=username, pw_hash=hashed)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def authenticate_user(db: Session, username: str, password: str):
    user = db.query(User).filter_by(username=username).first()
    if not user:
        return None
    if not pwd_context.verify(password, user.pw_hash):
        return None
    return user


def create_token(user: User):
    payload = {"sub": user.username, "user_id": user.id}
    token = jwt.encode(payload, SECRET_KEY, algorithm="HS256")
    return token


def get_user_from_token(token: str, db: Session) -> Optional[User]:
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
        user_id = payload.get('user_id')
        return db.query(User).get(user_id)
    except Exception:
        return None


@router.post('/api/signup')
def signup(req: SignupRequest, db: Session = Depends(get_db)):
    existing = db.query(User).filter_by(username=req.username).first()
    if existing:
        raise HTTPException(status_code=400, detail='Username already exists')
    user = create_user(db, req.username, req.password)
    token = create_token(user)
    return {"token": token}


@router.post('/api/login')
def login(req: LoginRequest, db: Session = Depends(get_db)):
    user = authenticate_user(db, req.username, req.password)
    if not user:
        raise HTTPException(status_code=401, detail='Invalid credentials')
    token = create_token(user)
    return {"token": token}


@router.get('/api/me')
def me(token: str, db: Session = Depends(get_db)):
    user = get_user_from_token(token, db)
    if not user:
        raise HTTPException(status_code=401, detail='Invalid token')
    return {"username": user.username, "quota_remaining": user.quota_remaining}


@router.post('/api/me/api_key')
def set_api_key(token: str, api_key: str, db: Session = Depends(get_db)):
    user = get_user_from_token(token, db)
    if not user:
        raise HTTPException(status_code=401, detail='Invalid token')
    # encrypt
    user.encrypted_api_key = fernet.encrypt(api_key.encode()).decode()
    db.add(user)
    db.commit()
    return {"ok": True}


@router.get('/api/me/api_key')
def get_api_key(token: str, db: Session = Depends(get_db)):
    user = get_user_from_token(token, db)
    if not user:
        raise HTTPException(status_code=401, detail='Invalid token')
    if not user.encrypted_api_key:
        return {"api_key": None}
    try:
        return {"api_key": fernet.decrypt(user.encrypted_api_key.encode()).decode()}
    except Exception:
        return {"api_key": None}
