#define _GNU_SOURCE
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include "usbd_core.h"

extern const USBD_DescriptorsTypeDef FS_Desc;

/* Exercise the real descriptor callbacks; only the MCU UID memory is simulated. */
int main(void)
{
  void *page = mmap((void *)0x1FFFF000UL, 4096, PROT_READ | PROT_WRITE,
                   MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE, -1, 0);
  assert(page != MAP_FAILED);
  volatile uint32_t *uid = (volatile uint32_t *)0x1FFFF7ACUL;
  uid[0] = 0x01234567; uid[1] = 0x89ABCDEF; uid[2] = 0x00110022;
  uint16_t length = 0;
  uint8_t *device = FS_Desc.GetDeviceDescriptor(USBD_SPEED_FULL, &length);
  assert(length == 18);
  assert(device[16] == USBD_IDX_SERIAL_STR);
  /* Seeed recovery descriptor, with only iSerialNumber changed from 0 to 3. */
  const uint8_t expected_device[18] = {
    0x12, 0x01, 0x00, 0x01, 0, 0, 0, 0x40,
    0x72, 0x0c, 0x0c, 0x00, 0xff, 0x54, 0x0a, 0x04, 0x03, 0x01
  };
  assert(memcmp(device, expected_device, sizeof(expected_device)) == 0);
  assert(FS_Desc.GetSerialStrDescriptor != NULL);
  uint8_t *serial = FS_Desc.GetSerialStrDescriptor(USBD_SPEED_FULL, &length);
  assert(length == 50 && serial[0] == 50 && serial[1] == USB_DESC_TYPE_STRING);
  const char *expected = "0123456789ABCDEF00110022";
  for (unsigned i = 0; i < 24; ++i) {
    assert(serial[2 + i * 2] == expected[i]);
    assert(serial[3 + i * 2] == 0);
  }
  uint8_t previous[50];
  memcpy(previous, serial, 50);
  assert(memcmp(previous, FS_Desc.GetSerialStrDescriptor(USBD_SPEED_FULL, &length), 50) == 0);
  /* Every UID bit must be represented, with no sum/XOR collision or truncation. */
  for (unsigned word = 0; word < 3; ++word) {
    for (unsigned bit = 0; bit < 32; ++bit) {
      uid[word] ^= (uint32_t)1 << bit;
      serial = FS_Desc.GetSerialStrDescriptor(USBD_SPEED_FULL, &length);
      assert(memcmp(previous, serial, 50) != 0);
      uid[word] ^= (uint32_t)1 << bit;
    }
  }
  uid[0] = 0; uid[1] = 0; uid[2] = 0;
  serial = FS_Desc.GetSerialStrDescriptor(USBD_SPEED_FULL, &length);
  for (unsigned i = 0; i < 24; ++i) assert(serial[2 + 2 * i] == '0');
  uid[0] = UINT32_MAX; uid[1] = UINT32_MAX; uid[2] = UINT32_MAX;
  serial = FS_Desc.GetSerialStrDescriptor(USBD_SPEED_FULL, &length);
  for (unsigned i = 0; i < 24; ++i) assert(serial[2 + 2 * i] == 'F');
  puts("PASS: USB descriptor, 96-bit UID, UTF-16LE, repeatability, 96 single-bit differences, boundaries");
  return munmap(page, 4096);
}
