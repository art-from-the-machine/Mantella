import src.utils as utils
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from openai.types.chat import ChatCompletionMessageParam
import unicodedata
from src.config.config_loader import ConfigLoader
from src.image.image_manager import ImageManager
from src.llm.client_base import ClientBase
from src.llm.sonnet_cache_connector import SonnetCacheConnector
from src.prompt_profile_manager import PromptSectionError
from src.prompt_label import label_prompt
from src.llm.messages import ImageMessage
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger

log = get_topic_logger(LogTopic.VISION)

class VisionCapture:
    '''One screenshot (and its transcription) shared by several requests, so only the first of them captures the game window
    '''
    def __init__(self, image: str | None = None) -> None:
        self.image: str | None = image
        self.transcription: str | None = None

    def __deepcopy__(self, memo: dict) -> "VisionCapture":
        # Messages are deep-copied for each NPC's request (Game Master Mode). They keep sharing one picture, so a Custom Vision
        # Model describes it only once
        return self

def image_manager_for(config: ConfigLoader) -> ImageManager:
    '''Takes the pictures of the game window, with the Vision settings'''
    return ImageManager(config.game,
                        config.save_folder,
                        config.save_screenshot,
                        config.image_quality,
                        config.low_resolution_mode,
                        config.resize_method,
                        config.capture_offset,
                        config.use_game_screenshots,
                        config.game_path)

class ImageClient(ClientBase):
    '''Image class to handle LLM vision
    '''
    @utils.time_it
    def __init__(self, config: ConfigLoader, secret_key_file: str, image_secret_key_file: str) -> None:
        self.__config = config    
        self.__custom_vision_model: bool = config.custom_vision_model

        if self.__custom_vision_model: # if using a custom model for vision, load these custom config values
            setup_values = {'api_url': config.vision_llm_api, 'llm': config.vision_llm, 'llm_params': config.vision_llm_params, 'custom_token_count': config.vision_custom_token_count, 'response_timeout': config.llm_response_timeout}
        else: # default to base LLM config values
            setup_values = {'api_url': config.llm_api, 'llm': config.llm, 'llm_params': config.llm_params, 'custom_token_count': config.custom_token_count, 'response_timeout': config.llm_response_timeout}
        
        from src.llm.key_file_resolver import key_file_resolver
        service_key_files = key_file_resolver.get_key_files_for_service(setup_values['api_url'], secret_key_file)
        from src.llm import player2
        super().__init__(**setup_values, secret_key_files=[image_secret_key_file, *service_key_files], player2_feature=player2.VISION)

        try:
            self._sonnet_cache_connector = SonnetCacheConnector(getattr(config, 'sonnet_prompt_caching_enabled', False))
        except Exception:
            self._sonnet_cache_connector = SonnetCacheConnector(False)

        if self.__custom_vision_model:
            if self._is_local:
                log.info(f"Running local vision model")
            else:
                log.info(f"Running Mantella with custom vision model '{config.vision_llm}'")

        self.__end_of_sentence_chars = ['.', '?', '!', ';', '。', '？', '！', '；', '：']
        self.__end_of_sentence_chars = [unicodedata.normalize('NFKC', char) for char in self.__end_of_sentence_chars]

        self.__vision_prompt: str = self.__format_vision_prompt(config)
        self.__detail: str = "low" if config.low_resolution_mode else "high"
        self.__image_manager: ImageManager | None = image_manager_for(config)
    
    def __format_vision_prompt(self, config: ConfigLoader) -> str:
        try:
            expanded = config.prompt_profile_manager.resolve_prompt("vision_prompt", config.vision_prompt)
            return expanded.format(game=config.game.display_name)
        except PromptSectionError as e:
            log.error(str(e))
            return ""

    @utils.time_it
    def add_image_to_messages(self, openai_messages: list[ChatCompletionMessageParam], vision_hints: str, capture: VisionCapture | None = None) -> list[ChatCompletionMessageParam]:
        '''Adds a captured image to the latest user message

        Args:
            openai_messages (list[ChatCompletionMessageParam]): The existing list of messages in the OpenAI format
            capture (VisionCapture | None): reuses the screenshot (and transcription) it holds. Takes a new screenshot and stores it there if it holds none

        Returns:
            list[ChatCompletionMessageParam]: The updated list of messages with the image added
        '''
        image = capture.image if capture else None
        if image is None:
            image = self.__image_manager.get_image()
            if capture:
                capture.image = image
        if image is None:
            return openai_messages
        
        if not self.__custom_vision_model:
            # Add the image to the last user message or create a new message if needed
            if openai_messages and openai_messages[-1]['role'] == 'user':
                openai_messages[-1]['content'] = [
                    {"type": "text", "text": openai_messages[-1]['content']},
                    {"type": "image_url", "image_url": {"url":  f"data:image/jpeg;base64,{image}", "detail": self.__detail}}
                ]
            else:
                openai_messages.append({
                    "role": "user",
                    "content": [
                        {"type": "text", "text": vision_hints},
                        {"type": "image_url", "image_url": {"url":  f"data:image/jpeg;base64,{image}", "detail": self.__detail}}
                    ]
                })
        else:
            if not self.__vision_prompt:
                return openai_messages
            image_transcription = capture.transcription if capture else None
            if not image_transcription:
                if len(vision_hints) > 0:
                    vision_prompt = f"{self.__vision_prompt}\n{vision_hints}"
                else:
                    vision_prompt = self.__vision_prompt
                vision_prompt = label_prompt(vision_prompt, self.__config.prompt_profile_manager, "vision_prompt")
                image_msg_instance = ImageMessage(self.__config, image, vision_prompt, self.__detail, True)
                image_transcription = self.request_call(image_msg_instance, topic_log=get_topic_logger(LogTopic.VISION))
                if image_transcription:
                    last_punctuation = max(image_transcription.rfind(p) for p in self.__end_of_sentence_chars)
                    # filter transcription to full sentences
                    image_transcription = image_transcription if last_punctuation == -1 else image_transcription[:last_punctuation + 1]

                    log.info(f"Image transcription: {image_transcription}")
                    if capture:
                        capture.transcription = image_transcription
                else:
                    utils.play_error_sound()
                    log.warning(f"The vision model {self.model_name} sent back no description of the screenshot, so the NPC answers without "
                                    f"seeing it. The model may not be able to read images, or it ran out of room before writing one: try a "
                                    f"higher max_tokens in Custom Vision Model Parameters, or another Custom Vision Model")
            if image_transcription:
                # Add the image to the last user message or create a new message if needed
                if openai_messages and openai_messages[-1]['role'] == 'user':
                    openai_messages[-1]['content'] = [
                        {"type": "text", "text": f"*{image_transcription}*\n{openai_messages[-1]['content']}"}
                    ]
                else:
                    openai_messages.append({
                        "role": "user",
                        "content": [
                            {"type": "text", "text": f"*{image_transcription}*"}
                        ]
                    })

        return openai_messages

    @utils.time_it
    def hot_swap_settings(self, config: ConfigLoader, secret_key_file: str, image_secret_key_file: str) -> bool:
        """Attempts to hot-swap settings without recreating the client instance.
        
        Args:
            config: Updated config loader instance
            secret_key_file: Updated secret key file
            image_secret_key_file: Updated image secret key file
            
        Returns:
            bool: True if hot-swap was successful, False otherwise
        """
        from src.llm.key_file_resolver import key_file_resolver
        try:
            # Update config reference
            self.__config = config
            
            # Update custom vision model flag
            self.__custom_vision_model = config.custom_vision_model
            
            # Determine which config values to use based on custom vision model setting
            if self.__custom_vision_model:
                # Use custom vision model settings
                base_success = super().hot_swap_settings(
                    config.vision_llm_api,
                    config.vision_llm,
                    config.vision_llm_params,
                    config.vision_custom_token_count,
                    [image_secret_key_file, *key_file_resolver.get_key_files_for_service(config.vision_llm_api, secret_key_file)],
                    response_timeout=config.llm_response_timeout,
                )
            else:
                # Use main LLM settings
                base_success = super().hot_swap_settings(
                    config.llm_api,
                    config.llm,
                    config.llm_params,
                    config.custom_token_count,
                    [image_secret_key_file, *key_file_resolver.get_key_files_for_service(config.llm_api, secret_key_file)],
                    response_timeout=config.llm_response_timeout,
                )
            
            if not base_success:
                return False
            
            # Update Sonnet cache connector with new config
            try:
                self._sonnet_cache_connector = SonnetCacheConnector(getattr(config, 'sonnet_prompt_caching_enabled', False))
            except Exception as e:
                log.warning(f"Failed to update Sonnet cache connector during hot-swap: {e}")
            
            # Update vision-specific settings
            self.__vision_prompt = self.__format_vision_prompt(config)
            self.__detail = "low" if config.low_resolution_mode else "high"
            
            # Update image manager with new settings
            self.__image_manager = image_manager_for(config)
            
            log.debug("ImageClient hot-swap completed successfully")
            return True
            
        except Exception as e:
            log.error(f"ImageClient hot-swap failed: {e}")
            return False