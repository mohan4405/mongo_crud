from fastapi import FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
# Import the Pydantic V2 necessary tools
from pydantic_core import CoreSchema, PydanticCustomError, core_schema 
from typing import List, Optional, Any, Dict
from bson import ObjectId
from pymongo import MongoClient
import os
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# --- MongoDB Setup ---
MONGO_URI = os.getenv("MONGO_URI")
if not MONGO_URI:
    # Handle the error gracefully if the environment variable is missing
    raise ValueError("MONGO_URI not found. Please set it in your .env file.")

DATABASE_NAME = "Employee_Database"
COLLECTION_NAME = "employees_collection"

try:
    # Initialize MongoDB client and collections
    client = MongoClient(MONGO_URI)
    db = client[DATABASE_NAME]
    employee_collection = db[COLLECTION_NAME]
    # Verify connection
    client.admin.command('ping')
    print("✅ MongoDB connection successful.")
except Exception as e:
    print(f"❌ MongoDB connection failed: {e}")
    # Consider raising an error or exiting if database connection is critical

# --- Pydantic Helpers for MongoDB ObjectId (Updated for Pydantic V2) ---

class PyObjectId(ObjectId):
    """
    Custom Pydantic type to handle MongoDB's ObjectId conversion and validation.
    Uses Pydantic V2 methods.
    """
    @classmethod
    def __get_pydantic_core_schema__(
        cls, source_type: Any, handler: Any
    ) -> CoreSchema:
        """
        Defines how Pydantic should handle this type during validation.
        It specifies that the input should be handled as a string, then validated.
        """
        return core_schema.json_or_python_schema(
            # Define how to handle Python objects (e.g., existing ObjectId instances)
            python_schema=core_schema.with_info_plain_validator_function(cls.__validate),
            # Define how to handle JSON inputs (which come as strings)
            json_schema=core_schema.str_schema(),
            # Define how to handle transformation to the final Python type
            serialization=core_schema.plain_serializer_function_ser_schema(
                lambda x: str(x), info_arg=False, when_used='json'
            ),
        )

    @classmethod
    def __validate(cls, value: Any, handler: Any) -> ObjectId:
        """
        Internal validation function that checks if the input is a valid ObjectId.
        """
        if isinstance(value, ObjectId):
            return value
        
        try:
            return ObjectId(value)
        except Exception:
            raise PydanticCustomError("Invalid ObjectId", "Must be a valid MongoDB ObjectId string.")


# --- 2. Data Models (Pydantic) ---

# This model is used for data coming OUT of the API (i.e., responses)
class EmployeeOut(BaseModel):
    # Use PyObjectId for the MongoDB _id, aliased to 'id' for the frontend
    id: PyObjectId = Field(default_factory=PyObjectId, alias="_id") 
    emp_name: str
    position: str = "N/A" # FIX: Added default value for existing data without this field
    emp_sal: float
    is_active: bool = True # FIX: Added default value for existing data without this field

    # Model configuration for handling MongoDB specific serialization/deserialization
    model_config = {
        "populate_by_name": True,
        "json_encoders": {ObjectId: str},
        "arbitrary_types_allowed": True # Allows Pydantic to handle custom types like PyObjectId
    }

# This model is used for data coming INTO the API (i.e., POST request body)
class EmployeeIn(BaseModel):
    emp_name: str
    position: str = "Unassigned" # Add a default if the user doesn't provide it
    emp_sal: float
    is_active: bool = True

# Used for updating (PUT requests) - all fields are optional
class EmployeeUpdate(BaseModel):
    emp_name: Optional[str] = None
    position: Optional[str] = None
    emp_sal: Optional[float] = None
    is_active: Optional[bool] = None

# --- App Initialization and CORS ---

app = FastAPI(title="MongoDB Employee CRUD Backend")

# Allow your frontend (running on different ports/origins) to access the API
origins = [
    "http://localhost",
    "http://localhost:8080", # Python simple server
    "http://127.0.0.1:8080",
    "http://127.0.0.1:5500", # VS Code Live Server (common)
    "null", 
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"], 
    allow_headers=["*"], 
)

# --- 4. CRUD Endpoints (MongoDB Implementation) ---

# CREATE Operation (C)
@app.post("/employees/", response_model=EmployeeOut, status_code=status.HTTP_201_CREATED)
async def create_employee(employee: EmployeeIn):
    """Creates a new employee record in MongoDB."""
    employee_dict = employee.model_dump(by_alias=True)
    
    # Insert the document
    result = employee_collection.insert_one(employee_dict)
    
    # Retrieve the inserted document (including the new _id)
    new_employee = employee_collection.find_one({"_id": result.inserted_id})
    if new_employee:
        return new_employee
    
    raise HTTPException(status_code=500, detail="Failed to retrieve newly created employee.")


# READ Operations (R)
@app.get("/employees/", response_model=List[EmployeeOut])
async def read_all_employees():
    """Retrieves a list of all employee records from MongoDB."""
    employees = list(employee_collection.find())
    
    # FIX: Explicitly convert MongoDB dictionary objects to Pydantic models using 
    # from_attributes=True to ensure missing fields use the default values defined in EmployeeOut.
    return [EmployeeOut.model_validate(emp, from_attributes=True) for emp in employees] # <-- FIX APPLIED HERE

@app.get("/employees/{employee_id}", response_model=EmployeeOut)
async def read_employee(employee_id: str):
    """Retrieves a single employee record by MongoDB ObjectId."""
    try:
        if not ObjectId.is_valid(employee_id):
            raise HTTPException(status_code=400, detail="Invalid ObjectId format.")
            
        employee = employee_collection.find_one({"_id": ObjectId(employee_id)})
        
        if employee:
            return employee
            
    except Exception as e:
        print(f"Error fetching employee: {e}")
        raise HTTPException(status_code=500, detail="Internal server error during database query.")

    raise HTTPException(status_code=404, detail=f"Employee with ID {employee_id} not found")

# UPDATE Operation (U)
@app.put("/employees/{employee_id}", response_model=EmployeeOut)
async def update_employee(employee_id: str, updated_data: EmployeeUpdate):
    """Updates an existing employee record by MongoDB ObjectId."""
    if not ObjectId.is_valid(employee_id):
        raise HTTPException(status_code=400, detail="Invalid ObjectId format.")

    update_data_dict = updated_data.model_dump(exclude_unset=True)
    
    if not update_data_dict:
        # We still need to confirm the employee exists before returning 400
        if employee_collection.find_one({"_id": ObjectId(employee_id)}) is None:
             raise HTTPException(status_code=404, detail=f"Employee with ID {employee_id} not found")
        
        return employee_collection.find_one({"_id": ObjectId(employee_id)})


    # Update the document
    update_result = employee_collection.update_one(
        {"_id": ObjectId(employee_id)},
        {"$set": update_data_dict}
    )

    # Fetch the updated document regardless of whether it was modified
    updated_employee = employee_collection.find_one({"_id": ObjectId(employee_id)})
    
    if updated_employee is None:
         raise HTTPException(status_code=404, detail=f"Employee with ID {employee_id} not found")
    
    return updated_employee


# DELETE Operation (D)
@app.delete("/employees/{employee_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_employee(employee_id: str):
    """Deletes an employee record by MongoDB ObjectId."""
    if not ObjectId.is_valid(employee_id):
        raise HTTPException(status_code=400, detail="Invalid ObjectId format.")
        
    delete_result = employee_collection.delete_one({"_id": ObjectId(employee_id)})

    if delete_result.deleted_count == 0:
        raise HTTPException(status_code=404, detail=f"Employee with ID {employee_id} not found")
    
    return