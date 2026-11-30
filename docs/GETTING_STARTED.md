# Getting started – printable hiking maps in four steps

You don't need any GIS knowledge for this. You install two things once, then
you type where your map should be and press a button.

## 1. Install QGIS (once, about 10 minutes)

QGIS is the free map program Kartenwerk runs in.

1. Open <https://qgis.org/download/>.
2. Download the **Long Term Release (LTR)** for your computer (Windows or macOS).
3. Run the installer and click *Next* until it is finished. All default options are fine.

On Linux, install QGIS from your distribution's software centre.

## 2. Install Kartenwerk (once, 2 minutes)

1. Download **`kartenwerk.zip`** from the
   [Releases page](https://github.com/Andoxtra/QGIS_Kartenwerk/releases)
   (the newest version at the top). Do **not** unzip it.
2. Start QGIS. In the menu choose **Plugins → Manage and Install Plugins…**.
3. On the left click **Install from ZIP**, choose the downloaded `kartenwerk.zip`
   and click **Install Plugin**. Confirm the security question with *Yes*.
4. Close the plugin window.

The first time, the **Quick map series** window opens by itself. Later you
find it as the first button in the *Kartenwerk* panel on the right, or under
**Plugins → Kartenwerk → Quick map series**.

## 3. Make your maps

The window has five steps. The box at the bottom tells you right away how
many map sheets and how many sheets of paper you will get, before anything is
downloaded.

1. **Where?** Paste the coordinates of the centre of your map, e.g.
   `48.0503, 8.2079`. In Google Maps: right-click the place, click the numbers
   at the top of the menu (they are copied), paste them here. Or click
   **Pick on map** and click the place in the QGIS map.
2. **How big, and how detailed?** Choose the area (e.g. *10 × 10 km*) and the
   scale. *1:15 000* is a detailed hiking map; *1:25 000* shows more area per
   sheet with less detail. The map sheets follow a fixed grid, so they usually
   cover a bit more than the area you asked for.
3. **Which maps?** Leave *Automatic*: it picks the best map for the place. If
   you have a GPX track of your route, choose it under **My route** and it is
   drawn on the map.
4. **Paper.** *Size of one map* is how big each map sheet is. *Paper in your
   printer* lets you print small maps on normal A4 paper, e.g. two A5 maps per
   A4 sheet, cut apart afterwards.
5. **Back side.** Tick *Print an aerial image on the back* for double-sided
   maps. *Mirror it* makes the aerial image line up with the map when you hold
   the sheet against the light; leave it off if you just want to look at it.

Press **Create PDFs**. Downloading the maps takes a while, longer for many
sheets. Afterwards the folder with the PDFs opens and a window
explains how to print them.

## 4. Print

- In the print window choose **Actual size / 100 %** and switch off
  *Fit to page*, otherwise the scale is wrong.
- For double-sided maps choose double-sided printing. Which "flip" setting is
  right is shown in the window after creating the PDFs; if the back comes out
  upside down, use the other one.
- Print **one sheet first** and check it.

More details, all settings and troubleshooting: see the [README](../README.md).
