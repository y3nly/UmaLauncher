"""CarrotBlender UDP packet framing, AES decryption, and msgpack decoding."""

import io
import traceback

from Cryptodome.Cipher import AES
from loguru import logger
import msgpack
from msgpack import Unpacker
import constants


def unpack(data: bytes, key: bytes, iv: bytes):
    """Decrypt a CarrotBlender AES-CBC payload and unpack its msgpack body."""
    cipher = AES.new(key, AES.MODE_CBC, iv=iv)
    decrypted = cipher.decrypt(data)[4:]
    return Unpacker(file_like=io.BytesIO(decrypted)).unpack()


def load_request_payload(message):
    """Decode a CarrotBlender request payload and strip sensitive header keys."""
    try:
        unpacked = (
            message
            if isinstance(message, dict)
            else msgpack.unpackb(message[4:], strict_map_key=False)
        )
        for key in constants.REQUEST_KEYS_TO_BE_REMOVED:
            unpacked.pop(key, None)
        return unpacked
    except Exception as exc:
        logger.error(f"Error unpacking request: {exc}\n{traceback.format_exc()}")
        return None


def process_datagram(owner, datagram, chunks_left=0):
    """Process one framed CarrotBlender UDP datagram on ``owner``.

    Returns the remaining multipart chunk count.
    """
    if not datagram:
        logger.error("Socket read no data")
        return chunks_left

    msg_type = datagram[0]
    if msg_type == 4:
        if len(datagram) < 2:
            logger.error(f"Invalid multipart header: {datagram.hex()}")
            return chunks_left
        chunks_left = datagram[1]
        owner._multipart_chunks = bytearray()
        owner.encrypted_data = owner._multipart_chunks
        logger.debug(f"Got multipart response header with {chunks_left} chunks")
        return chunks_left

    if len(datagram) < 3:
        logger.error(f"Invalid message (invalid length): {datagram.hex()}")
        return chunks_left

    msg_len = int.from_bytes(datagram[1:3], "big")
    if len(datagram) < msg_len + 3:
        logger.error(f"Invalid message (incomplete): {datagram.hex()}")
        return chunks_left
    message = datagram[3 : msg_len + 3]

    if msg_type == 0:
        owner.encrypted_data = message
        owner._multipart_chunks = None
        chunks_left = 0
    elif msg_type == 1:
        owner.key = message
    elif msg_type == 2:
        owner.iv = message
        if chunks_left > 0:
            logger.warning(f"Ignoring incomplete multipart message ({chunks_left} chunks missing)")
            owner.key = None
            owner.iv = None
            owner.encrypted_data = None
            owner._multipart_chunks = None
            return 0
        if owner.key is None or owner.encrypted_data in (None, b""):
            logger.warning("Ignoring message: data, key and/or IV is not set")
            owner.key = None
            owner.iv = None
            owner.encrypted_data = None
            owner._multipart_chunks = None
            return 0
        try:
            owner.handle_response(unpack(owner.encrypted_data, owner.key, owner.iv), is_json=True)
        except Exception as exc:
            logger.error(f"Error decoding and handling message: {exc}\n{traceback.format_exc()}")
        finally:
            owner.key = None
            owner.iv = None
            owner.encrypted_data = None
            owner._multipart_chunks = None
        return 0
    elif msg_type == 3:
        owner.handle_request(message, is_json=True)
    elif msg_type == 5:
        if chunks_left < 1:
            logger.error("Got unexpected multipart message chunk")
            return chunks_left
        chunks_left -= 1
        if owner._multipart_chunks is None:
            owner._multipart_chunks = bytearray(owner.encrypted_data or b"")
            owner.encrypted_data = owner._multipart_chunks
        owner._multipart_chunks.extend(message)
    else:
        logger.error(f"Invalid message type {msg_type}")
    return chunks_left
