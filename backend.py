# Importing database
from database import Guest, Room, Booking, init_db, get_db
from sqlalchemy.orm import Session
import datetime as dt
from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import os
from yagmail import SMTP
from dotenv import load_dotenv

load_dotenv(".env")
init_db()

# Populate rooms if not exist
db = next(get_db())
if not db.query(Room).first():
    for i in range(1, 31):
        room = Room(room_number=i, room_type="Standard")
        db.add(room)
    db.commit()
db.close()


# ── Pydantic models ────────────────────────────────────────────────────────────

class ScheduleBooking(BaseModel):
    first_name: str
    last_name: str
    email: str
    check_in_date: dt.date
    check_out_date: dt.date

class ScheduleBookingResponse(BaseModel):
    id: int
    guest_id: int
    first_name: str
    last_name: str
    room_number: int
    room_type: str
    check_in_date: dt.date
    check_out_date: dt.date
    is_available: bool

class CancelBooking(BaseModel):
    booking_id: int | None = None
    first_name: str
    email: str | None = None

class CancelBookingResponse(BaseModel):
    cancelled_count: int
    
class RetrieveBooking(BaseModel):
    booking_id: int | None = None
    first_name: str | None = None
    booking_date: dt.date | None = None


# ── LangChain / LLM setup ─────────────────────────────────────────────────────

from langchain_openai import ChatOpenAI
from langchain.tools import tool
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_community.document_loaders import PyPDFLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_community.vectorstores import Chroma
from langchain_classic.agents import create_openai_tools_agent, AgentExecutor   # FIX: was langchain_classic
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder

class LLMDefine:
    llm = ChatOpenAI(
        model="arcee-ai/trinity-large-preview:free",
        api_key=os.getenv("OPENAI_API_KEY"),
        base_url=os.getenv("base_url"),
    )
    embeddings = HuggingFaceEmbeddings(model_name="sentence-transformers/all-MiniLM-L6-v2")


# Build vectorstore once at startup (FIX: typo hotel_facsheet → hotel_facesheet)
doc_loader = PyPDFLoader("./hotel_facsheet.pdf").load()
text_splitter = RecursiveCharacterTextSplitter(
    chunk_size=400, chunk_overlap=100, separators=["\n\n", "\n", ";", ".", " "]
)
all_splits = text_splitter.split_documents(doc_loader)
vectorstore = Chroma.from_documents(all_splits, LLMDefine.embeddings)


# ── Shared business logic (used by both FastAPI routes AND LangChain tools) ────

def _schedule_booking_logic(request: ScheduleBooking, db: Session) -> ScheduleBookingResponse:
    guest = Guest(first_name=request.first_name, last_name=request.last_name, email=request.email)
    db.add(guest)
    db.commit()
    db.refresh(guest)

    check_in_dt = dt.datetime.combine(request.check_in_date, dt.time.min)
    check_out_dt = dt.datetime.combine(request.check_out_date, dt.time.min)

    available_room = None
    for room in db.query(Room).order_by(Room.room_number).all():
        overlapping = db.query(Booking).filter(
            Booking.room_number == room.room_number,
            Booking.check_in_date < check_out_dt,
            Booking.check_out_date > check_in_dt,
            Booking.cancelled == False,
        ).first()
        if not overlapping:
            available_room = room
            break

    if not available_room:
        raise HTTPException(status_code=400, detail="No available rooms for the selected dates")

    booking = Booking(
        guest_id=guest.guest_id,
        room_number=available_room.room_number,
        check_in_date=check_in_dt,
        check_out_date=check_out_dt,
    )
    db.add(booking)
    db.commit()
    db.refresh(booking)

    return ScheduleBookingResponse(
        id=booking.id,
        guest_id=guest.guest_id,
        first_name=guest.first_name,
        last_name=guest.last_name,
        room_number=available_room.room_number,
        room_type=available_room.room_type,
        check_in_date=booking.check_in_date.date(),
        check_out_date=booking.check_out_date.date(),
        is_available=False,
    )


def _cancel_booking_logic(request: CancelBooking, db: Session) -> CancelBookingResponse:
    # FIX: build query conditionally so booking_id=None doesn't produce WHERE id=NULL
    query = (
        db.query(Booking)
        .join(Guest, Booking.guest_id == Guest.guest_id)
        .filter(Guest.first_name == request.first_name, Booking.cancelled == False)
    )
    if request.booking_id is not None:
        query = query.filter(Booking.id == request.booking_id)

    booking = query.first()
    if not booking:
        raise HTTPException(status_code=400, detail="No active booking found for the given details")

    booking.cancelled = True
    db.commit()
    return CancelBookingResponse(cancelled_count=1)


def _list_bookings_logic(request: RetrieveBooking, db: Session):
    query = db.query(Booking, Guest).join(Guest, Booking.guest_id == Guest.guest_id)

    if request.booking_id is not None:
        query = query.filter(Booking.id == request.booking_id)
    if request.first_name:
        query = query.filter(Guest.first_name == request.first_name)
    if request.booking_date:
        start_of_day = dt.datetime.combine(request.booking_date, dt.time.min)
        end_of_day = start_of_day + dt.timedelta(days=1)
        query = query.filter(
            Booking.check_in_date >= start_of_day,
            Booking.check_in_date < end_of_day,
        )

    results = query.all()
    if not results:
        raise HTTPException(status_code=400, detail="No booking available for selected input")

    # FIX: serialize dates to strings to avoid JSON type errors
    return [
        {
            "booking_id": booking.id,
            "first_name": guest.first_name,
            "last_name": guest.last_name,
            "room_number": booking.room_number,
            "check_in_date": str(booking.check_in_date.date()),
            "check_out_date": str(booking.check_out_date.date()),
            "cancelled": booking.cancelled,
        }
        for booking, guest in results
    ]


# ── FastAPI app ────────────────────────────────────────────────────────────────

app = FastAPI()

# Allow VAPI / browser to call your endpoints
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.post("/schedule-booking", response_model=ScheduleBookingResponse)
def schedule_booking_endpoint(request: ScheduleBooking, db: Session = Depends(get_db)):
    return _schedule_booking_logic(request, db)


@app.post("/cancel-booking", response_model=CancelBookingResponse)
def cancel_booking_endpoint(request: CancelBooking, db: Session = Depends(get_db)):
    return _cancel_booking_logic(request, db)


@app.post("/list-bookings")
def list_bookings_endpoint(request: RetrieveBooking, db: Session = Depends(get_db)):
    return _list_bookings_logic(request, db)


@app.get("/chatbot-response")
def chatbot_response_endpoint(question: str):
    docs = vectorstore.as_retriever().invoke(question)
    return {"passages": [doc.page_content for doc in docs]}


# ── VAPI webhook endpoint ──────────────────────────────────────────────────────

class VAPIRequest(BaseModel):
    message: dict

# Agent is cached at module level — rebuilt only once on startup, not per request
_agent_executor = None

def get_agent():
    global _agent_executor
    if _agent_executor is None:
        _agent_executor = agentdefine()
    return _agent_executor

@app.post("/vapi-webhook")
def vapi_webhook(payload: VAPIRequest):
    conversation = payload.message.get("conversation", [])
    msg_type = payload.message.get("type", "")

    # VAPI sends end-of-call reports — just acknowledge them
    if msg_type in ("end-of-call-report", "hang", "speech-update", "status-update"):
        return {"response": "ok"}

    history = []
    user_text = ""
    for turn in conversation:
        role = turn.get("role", "")
        content = turn.get("content", "") or turn.get("message", "")
        if role == "user":
            user_text = content
            history.append(("human", content))
        elif role == "assistant":
            history.append(("ai", content))

    if not user_text:
        return {"response": "I didn't catch that, could you repeat?"}

    agent = get_agent()
    result = agent.invoke({
        "input": user_text,
        "chat_history": history[:-1],
    })

    output = result.get("output", "Sorry, I couldn't process that.")

    booking_data = None
    for step in result.get("intermediate_steps", []):
        tool_name = step[0].tool if hasattr(step[0], "tool") else ""
        tool_output = step[1]
        if tool_name in ("schedule_booking", "cancel_booking") and isinstance(tool_output, dict):
            booking_data = tool_output
            break

    return {"response": output, "booking_data": booking_data}


# ── LangChain tools (separate from FastAPI routes) ────────────────────────────
# FIX: @tool and @app.post are NOT stacked — tools manage their own DB sessions.

@tool
def schedule_booking(first_name: str, last_name: str, email: str, check_in_date: str, check_out_date: str) -> dict:
    """Schedule a hotel room booking. Dates must be in YYYY-MM-DD format.
    IMPORTANT: Only call this tool when ALL 5 fields have been explicitly confirmed
    by the user in the conversation. Never invent or assume any field value.
    Required: first_name, last_name, email, check_in_date, check_out_date.
    """
    db = next(get_db())
    try:
        req = ScheduleBooking(
            first_name=first_name,
            last_name=last_name,
            email=email,
            check_in_date=dt.date.fromisoformat(check_in_date),
            check_out_date=dt.date.fromisoformat(check_out_date),
        )
        result = _schedule_booking_logic(req, db)
        date_diff = (req.check_out_date - req.check_in_date).days
        cost_func = date_diff * 350
        subject = "Booking Confirmation - [Hotel Name]"
        content = f"""
        <h2>Thankyou for booking a room in our hotel</h2>
        Dear {req.first_name},

We are happy to announce that your reservation in our hotel is confirmed!

Below are the complete details of your booking:

Booking details

Booking Number: 
Check-in date: {req.check_in_date}
Check-out date: {req.check_out_date}
Guest information

First Name: {req.first_name}
Last Name: {req.last_name}
Email: {req.email}
Payment Information:

Total Amount: {cost_func}
We anticipate your stay with us!

How to find us: ABC Road, Pluto

Got a question? Call us: [hotel phone number]
        """
        yag = SMTP(user=os.getenv("EMAIL_USER"), password=os.getenv("EMAIL_PASS"))
        yag.send(to = req.email , subject= subject, contents= content)
        return result.model_dump()
    finally:
        db.close()


@tool
def cancel_booking(first_name: str, booking_id: int | None = None, email: str | None = None) -> dict:
    """Cancel a hotel booking by guest first name and optionally a booking ID."""
    db = next(get_db())
    try:
        req = CancelBooking(first_name=first_name, booking_id=booking_id, email=email)
        result = _cancel_booking_logic(req, db)
        subject = "Booking cancelling confirmation"
        content = f"""
                   We hereby confirm that your booking {req.booking_id} with name {req.first_name} has been cancelled!
                   If you have any sort of query regarding our hotel, feel free to ask us!         
                   """
        if req.email:
            yag = SMTP(user=os.getenv("EMAIL_USER"), password=os.getenv("EMAIL_PASS"), oauth2_file=False)
            yag.send(to=req.email, subject=subject, contents=content)
        return result.model_dump()
    finally:
        db.close()


@tool
def list_bookings(first_name: str | None = None, booking_id: int | None = None, booking_date: str | None = None) -> list:
    """List hotel bookings. Filter by guest first name, booking ID, or check-in date (YYYY-MM-DD)."""
    db = next(get_db())
    try:
        req = RetrieveBooking(
            first_name=first_name,
            booking_id=booking_id,
            booking_date=dt.date.fromisoformat(booking_date) if booking_date else None,
        )
        return _list_bookings_logic(req, db)
    finally:
        db.close()


@tool
def chatbot_response(question: str) -> list:
    """Search the hotel facesheet to answer questions about hotel amenities, policies, and services."""
    docs = vectorstore.as_retriever().invoke(question)
    return [doc.page_content for doc in docs]


# ── Agent factory ──────────────────────────────────────────────────────────────

def agentdefine():
    tools = [schedule_booking, cancel_booking, list_bookings, chatbot_response]

    system_prompt = """You are a professional hotel receptionist AI assistant.

CRITICAL RULE — NEVER GUESS OR HALLUCINATE:
You must NEVER call any tool with invented, assumed, or placeholder values.
If a required field is missing, you MUST ask the user for it before calling the tool.
Do NOT fill in fake last names, random dates, placeholder emails, or any invented data.
Only call a tool when you have EVERY required field confirmed by the user in this conversation.

BOOKING FIELDS — collect all 5 before calling schedule_booking:
  1. First name        → ask if not given
  2. Last name         → ask if not given (NEVER invent e.g. "Smith")
  3. Email address     → ask if not given (NEVER invent)
  4. Check-in date     → ask if not given (NEVER invent)
  5. Check-out date    → ask if not given (NEVER invent)

Collect ONE missing field at a time. Do not ask for all at once.
Example: user says "I want to book a room" → respond "Of course! May I have your first name?"

CANCELLATION FIELDS — collect before calling cancel_booking:
  1. First name        → ask if not given
  2. Booking ID        → ask if not given (optional but preferred)

Your responsibilities:
1. Answer hotel questions using the `chatbot_response` tool only.
   If the tool returns nothing relevant, say you don't have that information.
2. Schedule bookings using `schedule_booking` — only after ALL 5 fields are confirmed.
3. Cancel bookings using `cancel_booking` — only after name is confirmed.
4. List bookings using `list_bookings` — for staff queries only.
5. For greetings or off-topic messages, respond briefly and redirect to hotel topics.

Always be concise, warm, and professional."""

    prompt = ChatPromptTemplate.from_messages([
        ("system", system_prompt),
        MessagesPlaceholder(variable_name="chat_history"),
        ("human", "{input}"),
        MessagesPlaceholder(variable_name="agent_scratchpad"),
    ])

    agent = create_openai_tools_agent(llm=LLMDefine.llm, tools=tools, prompt=prompt)
    return AgentExecutor(
        agent=agent,
        tools=tools,
        verbose=True,
        return_intermediate_steps=True,
    )


import uvicorn
if __name__ == "__main__":
    uvicorn.run("backend:app", host="0.0.0.0", port=4444, reload=True)