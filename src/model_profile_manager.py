import json
import os
from typing import Dict, List, Optional, Any
from pathlib import Path
import sys
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger

log = get_topic_logger(LogTopic.MODELS_AND_PROFILES)


class ModelProfile:
    """Represents a model profile with LLM parameters"""
    
    MAX_PROFILES_PER_MODEL = 10

    def __init__(
        self,
        name: str,
        service: str,
        model: str,
        parameters: Dict[str, Any],
        slot: int = 1,
        enabled: bool = True,
        weight: float = 1.0
    ):
        self.name = name
        self.service = service
        self.model = model
        self.parameters = parameters
        self.slot = slot
        self.enabled = enabled
        self.weight = max(0.0, float(weight))
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert profile to dictionary for JSON serialization"""
        # Map display names to short service identifiers and back
        service_map = {
            "OpenRouter": "or",
            "NanoGPT": "nano", 
            "OpenAI": "openai"
        }
        display_name_map = {v: k for k, v in service_map.items()}
        
        service_id = service_map.get(self.service, self.service.lower())
        service_display = display_name_map.get(service_id, self.service)
        
        result = {
            "name": self.name,
            "service": service_id,  # Short identifier for consistency
            "service_display_name": service_display,  # Human readable name
            "model": self.model,
            "parameters": self.parameters
        }
        if self.slot != 1:
            result["slot"] = self.slot
        if not self.enabled:
            result["enabled"] = False
        if self.weight != 1.0:
            result["weight"] = self.weight
        return result
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'ModelProfile':
        """Create profile from dictionary (JSON deserialization)"""
        # Handle both old and new formats
        if "service_display_name" in data:
            # New format - use display name for internal storage
            service = data["service_display_name"]
        else:
            # Legacy format or short identifier - map back to display name
            service_map = {
                "or": "OpenRouter",
                "nano": "NanoGPT", 
                "openai": "OpenAI"
            }
            service = service_map.get(data["service"], data["service"])
        
        return cls(
            name=data["name"],
            service=service,
            model=data["model"],
            parameters=data["parameters"],
            slot=int(data.get("slot", 1)),
            enabled=bool(data.get("enabled", True)),
            weight=float(data.get("weight", 1.0))
        )
    
    def get_profile_id(self) -> str:
        """Generate a unique ID for this profile"""
        # Map display names to short service identifiers
        service_map = {
            "OpenRouter": "or",
            "NanoGPT": "nano", 
            "OpenAI": "openai"
        }
        service_id = service_map.get(self.service, self.service.lower())
        base_id = f"{service_id}:{self.model}"
        return base_id if self.slot == 1 else f"{base_id}#profile-{self.slot}"


class ModelProfileManager:
    """Manages model profiles with JSON-based storage"""
    
    def __init__(self, storage_path: Optional[str] = None):
        """
        Initialize the profile manager
        
        Args:
            storage_path: Optional path to the profiles storage file.
                         If None, defaults to data/model_profiles.json
        """
        if storage_path is None:
            # Use data directory relative to current working directory (like character CSV files)
            
            
            if getattr(sys, 'frozen', False):
                # Running as exe - use path relative to exe location
                exe_dir = os.path.dirname(sys.executable)
                data_dir = Path(exe_dir) / "data"
            else:
                # Running as script - use relative path from current working directory
                data_dir = Path("data")
            
            data_dir.mkdir(parents=True, exist_ok=True)
            self.storage_path = data_dir / "model_profiles.json"

        else:
            self.storage_path = Path(storage_path)
        
        self._profiles: Dict[str, ModelProfile] = {}
        self._load_profiles()
    
    def _load_profiles(self) -> None:
        """Load profiles from JSON storage"""
        try:            
            if self.storage_path.exists():
                with open(self.storage_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    
                    # Handle both old and new formats
                    if "profiles" in data:
                        # New format
                        profiles_data = data["profiles"]
                        version = data.get("metadata", {}).get("version", "1.0")
                        log.debug(f"Loading profile format version {version}")
                    else:
                        # Legacy format - convert on the fly
                        profiles_data = data
                        log.debug("Loading legacy profile format")
                    
                    self._profiles = {
                        profile_id: ModelProfile.from_dict(profile_data)
                        for profile_id, profile_data in profiles_data.items()
                    }
                    
                log.debug(f"Loaded {len(self._profiles)} model profiles from {self.storage_path}")
            else:
                log.debug(f"No existing model profiles found at {self.storage_path}, starting with empty profiles")
        except Exception as e:
            log.error(f"Error loading model profiles from {self.storage_path}: {e}")
            self._profiles = {}
    
    def _save_profiles(self) -> None:
        """Save profiles to JSON storage"""
        try:
            # Ensure directory exists
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            
            # Convert profiles to new format with metadata
            profiles_data = {
                profile_id: profile.to_dict()
                for profile_id, profile in self._profiles.items()
            }
            
            data = {
                "profiles": profiles_data,
                "metadata": {
                    "version": "2.1",
                    "total_profiles": len(self._profiles)
                }
            }
            
            with open(self.storage_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            
            log.debug(f"Saved {len(self._profiles)} model profiles to {self.storage_path}")
        except Exception as e:
            log.error(f"Error saving model profiles: {e}")
    
    def get_service_short_name(self, service: str) -> str:
        """
        Convert service display name to short format used in profile IDs
        
        Args:
            service: Service display name (e.g., 'OpenRouter', 'OpenAI')
        
        Returns:
            Short service name (e.g., 'or', 'openai')
        """
        service_mapping = {
            'OpenRouter': 'or',
            'OpenAI': 'openai', 
            'NanoGPT': 'nano',
            'KoboldCpp': 'kobold',
            'textgenwebui': 'textgen'
        }
        return service_mapping.get(service, service.lower())

    def get_profile_id(self, service: str, model: str, slot: int = 1) -> str:
        """Return the stable storage ID for a model profile slot."""
        base_id = f"{self.get_service_short_name(service)}:{model}"
        return base_id if slot == 1 else f"{base_id}#profile-{slot}"

    def create_or_update_profile(self, service: str, model: str, parameters: Dict[str, Any]) -> bool:
        """
        Create or update a model profile
        
        Args:
            service: LLM service (e.g., 'OpenRouter', 'OpenAI')
            model: Model identifier
            parameters: Dictionary of model parameters
        
        Returns:
            True if profile was created/updated successfully, False otherwise
        """
        try:
            # Use model name as the profile name
            name = model.split('/')[-1] if '/' in model else model
            profile = ModelProfile(name, service, model, parameters)
            profile_id = profile.get_profile_id()
            
            # Always allow overwrite since each model has only one profile
            self._profiles[profile_id] = profile
            self._save_profiles()
            
            action = "Updated" if profile_id in self._profiles else "Created"
            log.info(f"{action} model profile: {profile_id}")
            return True
            
        except Exception as e:
            log.error(f"Error creating/updating model profile: {e}")
            return False

    def save_profile_slots(
        self,
        service: str,
        model: str,
        slots: List[Optional[Dict[str, Any]]],
        enabled_slots: List[bool],
        weight_slots: Optional[List[float]] = None
    ) -> bool:
        """Save up to ten fixed profile slots without deleting existing profiles."""
        try:
            if len(slots) > ModelProfile.MAX_PROFILES_PER_MODEL:
                raise ValueError("A model can have at most 10 profiles")

            name = model.split('/')[-1] if '/' in model else model
            changed = False
            for index in range(ModelProfile.MAX_PROFILES_PER_MODEL):
                slot = index + 1
                profile_id = self.get_profile_id(service, model, slot)
                parameters = slots[index] if index < len(slots) else None
                enabled = enabled_slots[index] if index < len(enabled_slots) else False
                weight = weight_slots[index] if weight_slots and index < len(weight_slots) else 1.0
                if weight < 0:
                    raise ValueError("Profile weights cannot be negative")
                existing = self._profiles.get(profile_id)

                # Empty UI slots never remove previously saved profile data.
                if parameters is None:
                    if existing and existing.enabled != enabled:
                        existing.enabled = enabled
                        changed = True
                    if existing and existing.weight != weight:
                        existing.weight = weight
                        changed = True
                    continue

                self._profiles[profile_id] = ModelProfile(
                    name=name,
                    service=service,
                    model=model,
                    parameters=parameters,
                    slot=slot,
                    enabled=enabled,
                    weight=weight
                )
                changed = True

            if changed:
                self._save_profiles()
            return True
        except Exception as e:
            log.error(f"Error saving model profile slots: {e}")
            return False
    
    def update_profile(self, profile_id: str, name: str, service: str, model: str, parameters: Dict[str, Any]) -> bool:
        """
        Update an existing model profile
        
        Args:
            profile_id: ID of the profile to update
            name: New name for the profile
            service: New service
            model: New model
            parameters: New parameters
        
        Returns:
            True if profile was updated successfully, False otherwise
        """
        try:
            if profile_id not in self._profiles:
                log.warning(f"Profile with ID {profile_id} not found")
                return False
            
            # Create new profile and check if the new ID conflicts with existing profiles
            new_profile = ModelProfile(name, service, model, parameters)
            new_profile_id = new_profile.get_profile_id()
            
            if new_profile_id != profile_id and new_profile_id in self._profiles:
                log.warning(f"Cannot update profile: new ID {new_profile_id} already exists")
                return False
            
            # Remove old profile if ID changed
            if new_profile_id != profile_id:
                del self._profiles[profile_id]
            
            self._profiles[new_profile_id] = new_profile
            self._save_profiles()
            log.info(f"Updated model profile: {profile_id} -> {new_profile_id}")
            return True
            
        except Exception as e:
            log.error(f"Error updating model profile: {e}")
            return False
    
    def delete_profile(self, profile_id: str) -> bool:
        """
        Delete a model profile
        
        Args:
            profile_id: ID of the profile to delete
        
        Returns:
            True if profile was deleted successfully, False otherwise
        """
        try:
            if profile_id not in self._profiles:
                log.warning(f"Profile with ID {profile_id} not found")
                return False
            
            del self._profiles[profile_id]
            self._save_profiles()
            log.info(f"Deleted model profile: {profile_id}")
            return True
            
        except Exception as e:
            log.error(f"Error deleting model profile: {e}")
            return False
    
    def get_profile(self, service: str, model: str) -> Optional[ModelProfile]:
        """
        Get a model profile by service and model
        
        Args:
            service: LLM service (e.g., 'OpenRouter', 'OpenAI') 
            model: Model identifier
        
        Returns:
            ModelProfile if found, None otherwise
        """
        # Convert service to short format for profile lookup
        service_short = self.get_service_short_name(service)
        profile_id = f"{service_short}:{model}"
        return self._profiles.get(profile_id)
    
    def get_profile_by_id(self, profile_id: str) -> Optional[ModelProfile]:
        """
        Get a specific model profile by ID
        
        Args:
            profile_id: ID of the profile to retrieve
        
        Returns:
            ModelProfile if found, None otherwise
        """
        return self._profiles.get(profile_id)
    
    def select_profile(
        self,
        service: str,
        model: str,
        random_enabled: bool = True
    ) -> Optional[ModelProfile]:
        """Select an enabled profile, falling back to Profile 1."""
        profiles = list(self.get_profiles_for_model(service, model).values())
        profiles.sort(key=lambda profile: profile.slot)
        if not profiles:
            return None

        if random_enabled:
            enabled_profiles = [
                profile
                for profile in profiles
                if profile.enabled and profile.weight > 0
            ]
            if enabled_profiles:
                import random
                selected_profile = random.choices(
                    enabled_profiles,
                    weights=[profile.weight for profile in enabled_profiles],
                    k=1
                )[0]
                if len(enabled_profiles) > 1: # With one, nothing was picked
                    log.info(
                        f"Randomly selected model profile {selected_profile.slot} "
                        f"for {service}/{model}"
                    )
                return selected_profile

        return next((profile for profile in profiles if profile.slot == 1), None)

    def apply_profile_to_params(
        self,
        service: str,
        model: str,
        fallback_params: Dict[str, Any],
        random_enabled: bool = False
    ) -> Dict[str, Any]:
        """
        Apply profile parameters to existing LLM parameters if a profile exists
        
        Args:
            service: LLM service (e.g., 'OpenRouter', 'OpenAI')
            model: Model identifier
            fallback_params: Default parameters to use if no profile exists
        
        Returns:
            Dictionary of LLM parameters (either from profile or fallback)
        """
        try:
            profile = self.select_profile(service, model, random_enabled)
            if profile is not None:
                log.debug(f"Applying profile {profile.slot} parameters for {service}/{model}")
                return profile.parameters.copy()
            else:
                log.debug(f"No profile found for {service}/{model}, using fallback parameters")
                return fallback_params if fallback_params else {}
        except Exception as e:
            log.error(f"Error applying profile for {service}/{model}: {e}")
            return fallback_params if fallback_params else {}
    
    def has_profile(self, service: str, model: str) -> bool:
        """
        Check if a profile exists for the given service and model
        
        Args:
            service: LLM service (e.g., 'OpenRouter', 'OpenAI')
            model: Model identifier
        
        Returns:
            True if profile exists, False otherwise
        """
        try:
            return bool(self.get_profiles_for_model(service, model))
        except Exception as e:
            log.error(f"Error checking if profile exists for {service}/{model}: {e}")
            return False

    def get_all_profiles(self) -> Dict[str, ModelProfile]:
        """
        Get all model profiles
        
        Returns:
            Dictionary of profile_id -> ModelProfile
        """
        return self._profiles.copy()
    
    def get_profiles_for_service(self, service: str) -> Dict[str, ModelProfile]:
        """
        Get all profiles for a specific service
        
        Args:
            service: Service name to filter by
        
        Returns:
            Dictionary of profile_id -> ModelProfile for the specified service
        """
        return {
            profile_id: profile
            for profile_id, profile in self._profiles.items()
            if profile.service == service
        }
    
    def get_profiles_for_model(self, service: str, model: str) -> Dict[str, ModelProfile]:
        """
        Get all profiles for a specific model
        
        Args:
            service: Service name
            model: Model name
        
        Returns:
            Dictionary of profile_id -> ModelProfile for the specified model
        """
        requested_service = self.get_service_short_name(service)
        profiles = {
            profile_id: profile
            for profile_id, profile in self._profiles.items()
            if self.get_service_short_name(profile.service) == requested_service and profile.model == model
        }
        return dict(sorted(profiles.items(), key=lambda item: item[1].slot))

    def get_profile_slots(self, service: str, model: str) -> List[Optional[ModelProfile]]:
        """Return all ten profile slots in stable slot order."""
        profiles = self.get_profiles_for_model(service, model)
        profiles_by_slot = {profile.slot: profile for profile in profiles.values()}
        return [
            profiles_by_slot.get(slot)
            for slot in range(1, ModelProfile.MAX_PROFILES_PER_MODEL + 1)
        ]
    
    def get_profile_for_model(self, service: str, model: str) -> Optional[ModelProfile]:
        """
        Get the profile for a specific model
        
        Args:
            service: Service name (display name like "OpenRouter")
            model: Model name
        
        Returns:
            ModelProfile if found, None otherwise
        """
        return self.select_profile(service, model, random_enabled=False)
    
    def has_profile_for_model(self, service: str, model: str) -> bool:
        """
        Check if a profile exists for a specific model
        
        Args:
            service: Service name (display name like "OpenRouter")
            model: Model name
        
        Returns:
            True if profile exists, False otherwise
        """
        return bool(self.get_profiles_for_model(service, model))
    
    def get_all_available_profiles(self) -> List[Dict[str, str]]:
        """
        Get all available profiles for random selection
        
        Returns:
            List of dicts with service, model, and profile_id for each profile
        """
        profiles_list = []
        for profile_id, profile in self._profiles.items():
            # Extract service ID from profile ID (should be short format like 'nano', 'or')
            service_id = profile_id.split(':', 1)[0]
            profiles_list.append({
                "profile_id": profile_id,
                "service": service_id,  # Short identifier (or, nano, openai)
                "service_display": profile.service,  # Display name (OpenRouter, NanoGPT)
                "model": profile.model,
                "name": profile.name
            })
        return profiles_list
    
    def get_random_profile(self) -> Optional[Dict[str, Any]]:
        """
        Get a random profile for automatic selection
        
        Returns:
            Dict with profile info or None if no profiles exist
        """
        if not self._profiles:
            return None
        
        import random
        profile_id = random.choice(list(self._profiles.keys()))
        profile = self._profiles[profile_id]
        
        # Extract service ID from profile ID (should be short format like 'nano', 'or')
        service_id = profile_id.split(':', 1)[0]
        
        return {
            "profile_id": profile_id,
            "service": service_id,  # Short identifier for CSV compatibility (nano, or, openai)
            "service_display": profile.service,  # Display name (NanoGPT, OpenRouter, OpenAI)
            "model": profile.model,
            "parameters": profile.parameters,
            "name": profile.name
        } 