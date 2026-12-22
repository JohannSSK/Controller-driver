// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * Experimental rumble support for ShanWan 2563:0526 / 2563:0575 gamepads.
 *
 * These pads may expose no HID Output report, so the report is written
 * straight to the interrupt OUT endpoint with hid_hw_output_report().
 *
 * Which packet format (if any) a given firmware honours must be verified on
 * the hardware; select it with the "proto" module parameter.
 */

#include <linux/hid.h>
#include <linux/input.h>
#include <linux/module.h>
#include <linux/slab.h>
#include <linux/spinlock.h>
#include <linux/usb.h>
#include <linux/workqueue.h>

#define SHANWAN_BUF_LEN 9

static unsigned int proto;
module_param(proto, uint, 0644);
MODULE_PARM_DESC(proto, "0: 02 08 weak strong ff; 1: XInput-style 00 08 00 strong weak; 2: 02 strong weak ff");

struct shanwan {
	struct hid_device *hdev;
	struct work_struct work;
	spinlock_t lock;	/* protects strong, weak, removing */
	u8 strong;
	u8 weak;
	bool removing;
	bool has_ff;
};

static void shanwan_send(struct shanwan *sw, u8 strong, u8 weak)
{
	size_t len;
	u8 *buf;
	int ret;

	buf = kzalloc(SHANWAN_BUF_LEN, GFP_KERNEL);
	if (!buf)
		return;

	switch (proto) {
	case 1:
		/* buf[0] == 0 is the "no report ID" byte; usbhid strips it */
		buf[2] = 0x08;
		buf[4] = strong;
		buf[5] = weak;
		len = 9;
		break;
	case 2:
		buf[0] = 0x02;
		buf[1] = strong;
		buf[2] = weak;
		buf[3] = 0xff;
		len = 5;
		break;
	default:
		buf[0] = 0x02;
		buf[1] = 0x08;
		buf[2] = weak;
		buf[3] = strong;
		buf[4] = 0xff;	/* run until the next report */
		len = 8;
		break;
	}

	ret = hid_hw_output_report(sw->hdev, buf, len);
	if (ret < 0)
		hid_warn_ratelimited(sw->hdev, "rumble write failed: %d\n", ret);
	else
		hid_info_once(sw->hdev, "first rumble write ok: %d bytes, proto %u\n",
			      ret, proto);
	kfree(buf);
}

static void shanwan_work(struct work_struct *work)
{
	struct shanwan *sw = container_of(work, struct shanwan, work);
	unsigned long flags;
	u8 strong, weak;

	spin_lock_irqsave(&sw->lock, flags);
	strong = sw->strong;
	weak = sw->weak;
	spin_unlock_irqrestore(&sw->lock, flags);

	shanwan_send(sw, strong, weak);
}

/* Called by ff-memless in atomic context, so only queue the transfer. */
static int shanwan_play(struct input_dev *dev, void *data,
			struct ff_effect *effect)
{
	struct hid_device *hdev = input_get_drvdata(dev);
	struct shanwan *sw = hid_get_drvdata(hdev);
	unsigned long flags;

	if (effect->type != FF_RUMBLE)
		return 0;

	spin_lock_irqsave(&sw->lock, flags);
	sw->strong = effect->u.rumble.strong_magnitude >> 8;
	sw->weak = effect->u.rumble.weak_magnitude >> 8;
	if (!sw->removing)
		schedule_work(&sw->work);
	spin_unlock_irqrestore(&sw->lock, flags);

	return 0;
}

static bool shanwan_has_int_out(struct hid_device *hdev)
{
	struct usb_host_interface *alt;
	int i;

	if (!hid_is_usb(hdev))
		return false;

	alt = to_usb_interface(hdev->dev.parent)->cur_altsetting;
	for (i = 0; i < alt->desc.bNumEndpoints; i++)
		if (usb_endpoint_is_int_out(&alt->endpoint[i].desc))
			return true;

	return false;
}

static int shanwan_probe(struct hid_device *hdev, const struct hid_device_id *id)
{
	struct hid_input *hidinput;
	struct input_dev *input;
	struct shanwan *sw;
	int ret;

	sw = devm_kzalloc(&hdev->dev, sizeof(*sw), GFP_KERNEL);
	if (!sw)
		return -ENOMEM;

	sw->hdev = hdev;
	spin_lock_init(&sw->lock);
	INIT_WORK(&sw->work, shanwan_work);
	hid_set_drvdata(hdev, sw);

	ret = hid_parse(hdev);
	if (ret)
		return ret;

	ret = hid_hw_start(hdev, HID_CONNECT_DEFAULT & ~HID_CONNECT_FF);
	if (ret)
		return ret;

	/* Interface 1 (media keys) has no OUT endpoint: leave it input-only. */
	if (!shanwan_has_int_out(hdev) || list_empty(&hdev->inputs))
		return 0;

	hidinput = list_first_entry(&hdev->inputs, struct hid_input, list);
	input = hidinput->input;

	input_set_capability(input, EV_FF, FF_RUMBLE);
	ret = input_ff_create_memless(input, NULL, shanwan_play);
	if (ret) {
		hid_warn(hdev, "force feedback setup failed: %d\n", ret);
		return 0;
	}

	sw->has_ff = true;
	hid_info(hdev, "rumble enabled (proto %u)\n", proto);

	return 0;
}

static void shanwan_remove(struct hid_device *hdev)
{
	struct shanwan *sw = hid_get_drvdata(hdev);
	unsigned long flags;

	spin_lock_irqsave(&sw->lock, flags);
	sw->removing = true;
	spin_unlock_irqrestore(&sw->lock, flags);

	/* Must finish before hid_hw_stop() frees the OUT URB. */
	cancel_work_sync(&sw->work);
	if (sw->has_ff)
		shanwan_send(sw, 0, 0);

	hid_hw_stop(hdev);
}

static const struct hid_device_id shanwan_devices[] = {
	{ HID_USB_DEVICE(0x2563, 0x0526) },
	{ HID_USB_DEVICE(0x2563, 0x0575) },
	{ }
};
MODULE_DEVICE_TABLE(hid, shanwan_devices);

static struct hid_driver shanwan_driver = {
	.name		= "shanwan-rumble",
	.id_table	= shanwan_devices,
	.probe		= shanwan_probe,
	.remove		= shanwan_remove,
};
module_hid_driver(shanwan_driver);

MODULE_DESCRIPTION("Experimental rumble support for ShanWan gamepads");
MODULE_LICENSE("GPL");
