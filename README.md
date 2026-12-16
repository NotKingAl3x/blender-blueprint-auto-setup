# Blueprint Auto Setup

A Blender add-on that turns a car blueprint sheet into a ready-to-model reference setup in one click.

Load a sheet with the four standard views (side, front, top, rear), type the car's real **length, width and height**. The add-on finds each drawing, cuts it out, scales it to real size and places it around the origin, so it lines up when you press numpad 1 / 3 / 7.

It also **checks whether the blueprint is drawn correctly**. Many free blueprints are stretched or inconsistent between views, and it tells you before you spend hours modelling on a bad sheet.

## Features

- **Automatic view detection**: finds the side, front, top and rear drawings and works out which is which. It ignores watermarks, dimension lines, titles, download icons and logos.
- **Real-world scale**: the whole sheet is scaled from the length you enter, so every view shares one exact scale.
- **Correct placement**: side, front and rear stand on the ground (z = 0), and every view is centred. The car's front faces −Y, Blender's usual convention.
- **Blueprint check**: compares every view with your dimensions and with each other, then says *looks correct*, *slightly off (usually fine)* or *FAULTY*, with the % error per view.
- **Stretch correction**: fixes sheets that were drawn taller or flatter than the real car.
- **Works with many sheet styles**:
  - coloured sheets (vector-templates.com, the-blueprints.com style)
  - outline-only / line-art drawings (switches mode automatically)
  - dark sheets with light lines, as well as light sheets with dark lines
- **Crop margin slider**: keeps mirrors, fins, wings and antennas in the cut-out, or tightens it to hide dimension lines.
- **Manual override**: every crop box can be edited, swapped or flipped, with a preview of what was detected.
- **One setup per scene**: keep a different car in each scene.

## Requirements

- Blender **4.2 or newer** (developed and tested on Blender 5.1)
- Nothing else to install: it only uses what ships with Blender.

## Installation

1. Download [`blueprint_setup.py`](blueprint_setup.py). On that page, click the **Download raw file** button.
2. In Blender: **Edit → Preferences → Add-ons**. Click the **⌄** arrow in the top-right corner, then **Install from Disk…**
3. Pick `blueprint_setup.py` and make sure **Blueprint Auto Setup** is ticked.

## How to use

1. In the 3D Viewport press **N** and open the **Blueprints** tab.
2. Click the folder icon and choose your blueprint sheet (PNG, JPG or WebP).
3. Enter the car's real **Length**, **Width** (without mirrors) and **Height** in millimetres.
4. Click **Build Blueprint Setup**.
5. Check the result with **numpad 1** (front), **numpad 3** (side), **numpad 7** (top) and **Ctrl + numpad 1** (rear).

A wire box of exactly L × W × H is added, so you can see at a glance how well the drawing fits.

### Reading the check

| Result | Meaning |
|---|---|
| ✅ Blueprint looks correct | All views within 2.5% of the real dimensions. |
| ⚠️ Slightly off, usually fine | 2.5–5% off. Often line thickness, an antenna or different tyres. Tick **Correct stretched sheet** if you want an exact fit. |
| ❌ Blueprint is FAULTY | More than 5% off. If all heights are off the same way, the sheet is stretched: tick **Correct stretched sheet** and build again. Otherwise double-check the dimensions you typed. |

## Settings

**Main panel**

| Setting | What it does |
|---|---|
| Crop margin | How much of the sheet is kept around each drawing, as % of the car length (default 6%). Raise it if mirrors or fins are cut off, lower it to hide dimension lines. Click Build again to apply. |
| Correct stretched sheet | Fits the heights of the side, front and rear views to the real height, for faulty sheets. |
| Check Blueprint | Runs the check without rebuilding. |
| Remove Setup | Deletes this scene's blueprint objects. |

**Views (crop boxes)**

| Setting | What it does |
|---|---|
| Detect / Re-detect | Finds the four views again. |
| Show Detection | Makes an image with the detected boxes drawn on the sheet (red = side, green = front, blue = top, orange = rear). A dashed outline shows what the crop margin keeps. Open `BP_Detection` in an Image Editor to see it. |
| X / Y / W / H | Each view's box in sheet pixels, editable by hand. |
| Flip | Mirrors a view, for sheets where the car faces right. |
| Swap Side/Top, Swap Front/Rear | Fixes a mix-up between two views. |

**Options**

| Setting | What it does |
|---|---|
| One scale for all views | Scale every view from the side-view length (on by default). |
| Opacity | Transparency of the reference images. |
| Unselectable | Locks the references so you can't click them by accident. |
| Ortho views only | Hides the references in perspective view. |
| Dimension box | Adds the L × W × H wire box. |
| Save crops as PNG | Also writes the four cut-out views as PNG files next to the sheet. |
| Line-art sheet | Forces outline mode (normally detected automatically). |
| Ink threshold, Line removal | Fine-tuning for unusual sheets. |

## Tips and limitations

- The sheet should show the car **lengthwise in the side and top views**. Front and rear can be anywhere; whichever is higher (or further left) is treated as the front.
- For outline-only sheets, the car's outline needs to be **closed**. Small gaps of a pixel or two are fine.
- Very busy sheets, such as heavy dark watermark text drawn over the car, can confuse the detection. The check will flag the result, and you can fix the crop boxes by hand under **Views (crop boxes)**.
- Blueprints from websites are usually copyrighted by their authors. This repository contains no blueprints. Use sheets you are allowed to use.

## License

[GPL-3.0-or-later](LICENSE), the same licence family as Blender itself.
