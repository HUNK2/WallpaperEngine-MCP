<p align="center"><img src="docs/images/logo.png" width="140" alt="WallpaperEngine-MCP logo"></p>

<h1 align="center">WallpaperEngine-MCP</h1>

<p align="center"><b>Ask an AI to make you a living wallpaper, and it builds it in Wallpaper Engine.</b><br>Made by <a href="https://github.com/HUNK2">HUNK2</a></p>

![Six wallpapers made by AI agents with this tool: a neon grid, a lake at dusk, 3D shapes, a ringed planet, flowing colours with a word, and a snowy lake](docs/images/gallery.jpg)

You describe what you want, in your own words. The AI makes a real Wallpaper Engine project, opens it, looks at the result, fixes what's wrong, and hands it to you. You don't need to use the editor at all.

Any style works: retro neon, calm nature, abstract colour, space, 3D, minimal text, your own photo brought to life. Every picture on this page was made by an AI using this tool.

> An *MCP server* is a small add-on that gives an AI assistant (like Claude) new abilities. This one lets it make and test Wallpaper Engine wallpapers.

---

## What it can make

### Its own graphics code
The AI can write *shaders*, small programs that the graphics card runs for every pixel. That's how it makes things no ready-made effect can: a retro neon drive, flowing liquid colour, glass, ripples, glow.

| "A synthwave sunset with a moving grid" | "Slow flowing colours with one calm word" |
|---|---|
| ![Neon sun over a moving grid](docs/images/neon.jpg) | ![Flowing colours](docs/images/liquid.gif) |

### 3D, particles and effects
Shapes, your own 3D models and coloured lights; particles like rain, sparks and magic; and all 47 of the app's ready-made effects.

| "Glossy shapes slowly turning in coloured light" | "A ringed planet under northern lights" |
|---|---|
| ![3D shapes](docs/images/shapes.jpg) | ![A ringed planet](docs/images/space.jpg) |

### Whole worlds that follow your clock
Sky, sun, moon, stars, northern lights, planets, clouds, mountains, forests, water, fog, rain and snow. Dawn, day, dusk and night change with the real time, and the seasons can follow the calendar.

![The same wallpaper at dawn, day, dusk and night](docs/images/times-of-day.jpg)

![Spring, summer, autumn and winter](docs/images/seasons.jpg)

### Music that the wallpaper can see
A card or circle shows the song that's playing, with its cover, title and bars that move to the beat. When nothing is playing it turns into a quiet clock.

![Four different worlds, three with a music display](docs/images/four-worlds.jpg)

### And more
- **Bring a picture to life.** Hair that sways, breathing, blinking, branches that move when your mouse brushes them.
- **Give a flat photo real depth**, so it shifts in 3D as the mouse moves.
- **Web wallpapers** written in HTML and JavaScript, and video wallpapers.
- **Settings for you.** Sliders, switches and colour pickers show up in Wallpaper Engine's own sidebar.

---

## How the AI checks its own work

This is what makes the results good instead of "close enough". The AI doesn't guess. It can:

| | |
|---|---|
| 👀 **See it** | Open the wallpaper in a real window and look at screenshots and close-ups |
| ⏩ **Fast-forward time** | See how it looks hours or days later, at any time of day |
| 🎵 **Fake the music and mouse** | Test with a made-up song and a moving mouse (your real music is never used or shown) |
| 🩺 **Get a checkup** | Find missing files, broken code, settings that do nothing, and what makes it slow, in about a second |
| 🔧 **Understand errors** | Every error says where it came from and how to fix it |
| ↩️ **Undo** | Every change is recorded and can be undone |
| 🔍 **Look inside** | Hide or solo layers, see what an effect is doing, read what scripts print, measure how heavy each layer is |

---

## Setup

You need:
- **Windows** with **[Wallpaper Engine](https://store.steampowered.com/app/431960/Wallpaper_Engine/)** installed (it must be running to preview wallpapers)
- **[Python 3.11 or newer](https://www.python.org/downloads/)**
- An AI app that supports MCP, such as **[Claude Desktop](https://claude.ai/download)** or **Claude Code**
- *Optional:* [Node.js](https://nodejs.org/), so the checkup can also catch typing mistakes in scripts

**1. Download this project** (green **Code** button → **Download ZIP**, then unzip it), or:
```
git clone https://github.com/HUNK2/WallpaperEngine-MCP
```

**2. Install what it needs.** Open a terminal in the folder and run:
```
pip install -r requirements.txt
```

**3. Connect it to your AI.**

*Claude Code:*
```
claude mcp add wallpaper-engine -- python "C:\path\to\WallpaperEngine-MCP\wallpaper_mcp\server.py"
```

*Claude Desktop:* open **Settings → Developer → Edit Config** and add:
```json
{
  "mcpServers": {
    "wallpaper-engine": {
      "command": "python",
      "args": ["C:\\path\\to\\WallpaperEngine-MCP\\wallpaper_mcp\\server.py"]
    }
  }
}
```
Replace `C:\path\to` with where you put the folder, then restart the app.

**4. Ask for a wallpaper.** For example:
> Make me a calm wallpaper of a lake at night with northern lights. Keep it subtle. Show it to me, then copy it into Wallpaper Engine.

Wallpapers are saved in the `wallpapers` folder. When you like one, the AI can copy it into Wallpaper Engine so it shows up in your library and in the editor.

### If Wallpaper Engine isn't in the usual place
If you installed Steam somewhere else, tell the server where the app is before starting it:

| Setting | What it is | Default |
|---|---|---|
| `WALLPAPER_ENGINE_DIR` | Wallpaper Engine's folder | `C:\Program Files (x86)\Steam\steamapps\common\wallpaper_engine` |
| `WALLPAPER_PROJECTS_DIR` | Where new wallpapers are made | `wallpapers` in this folder |

In Claude Desktop, put them in an `"env": { ... }` block next to `"args"`.

---

## Good to know

- **Publishing is up to you.** The AI never uploads to the Steam Workshop or changes your desktop. Before you publish anything, read [Publishing to the Workshop safely](#publishing-to-the-workshop-safely) below.
- **It doesn't change Wallpaper Engine.** It reads the app's built-in effects and only writes inside its own `wallpapers` folder. With your OK, it can also add new folders to the app's own project folder, and it backs up a copy before updating it.
- **Nothing is sent anywhere**, apart from reading the official Wallpaper Engine documentation website.
- **Not supported yet:** animated 3D models, `.fbx` files and `.webm` videos inside scenes.

This is an unofficial fan project. It isn't made by or affiliated with the makers of Wallpaper Engine.

---

<details>
<summary><b>For developers: all 40 tools</b></summary>

| Tools | What they do |
|---|---|
| `create_wallpaper`, `get_wallpaper` | Make and read projects: 2D scene, 3D scene, web page or video |
| `check_wallpaper` | A full checkup without opening the app, with a fix for each finding |
| `change_history` | Every change, line by line, and going back to before any step |
| `build_world` | A whole landscape from matching parts, with the time of day and optionally the seasons |
| `split_picture`, `add_living_picture` | Cut a picture into parts and bring them to life with bones |
| `add_depth_picture` | Real depth for a flat picture |
| `add_music_stage` | The song that's playing, in the cover's colours |
| `preview_wallpaper` | Real screenshots, close-ups, clips and every error from the app |
| `test_wallpaper` | A silent test copy: later times, fake mouse, clicks and music, hide/solo, effect buffers, `console.log`, load per layer |
| `add_image_layer`, `add_text_layer`, `add_color_layer`, `add_sound_layer`, `add_adjustment_layer` | Add layers (images take `.mp4` too) |
| `add_model_layer`, `add_light` | 3D shapes, `.obj`, `.glb`, `.gltf`, and lights |
| `browse_catalog` | The app's effects, presets and particle parts |
| `add_preset`, `write_particle_system` | Ready-made or custom particles |
| `set_effect`, `write_custom_effect` | Use an effect, or write a shader, also in several passes |
| `update_layer`, `group_layers`, `duplicate_layer`, `add_layer`, `update_scene` | Move, restyle, reorder, group and copy layers |
| `remove` | Remove a layer, effect, setting or file |
| `animate_setting`, `set_layer_script`, `set_music_response` | Keyframes, scripts, or following the sound |
| `add_user_setting` | Controls in the app's sidebar |
| `read_file`, `write_file`, `edit_json`, `import_file` | Edit a project's files directly |
| `search_reference`, `read_reference` | The official docs and the app's own examples |
| `send_to_editor` | Copy a wallpaper into Wallpaper Engine's project folder |

Run the tests (Wallpaper Engine must be installed):
```
python tests/test_server.py
```

The server is plain Python using the [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk), Pillow, NumPy and SciPy. It drives the app only through its [command line](https://help.wallpaperengine.io/en/functionality/cli.html) and its log file; nothing in the app was decompiled or modified.

</details>

## Publishing to the Workshop safely

You can share wallpapers made with this tool on the Steam Workshop. Some mistakes there can get a Steam account **banned**, so follow these steps. They come from Wallpaper Engine's [official guide for AI assistants](https://docs.wallpaperengine.io/scene/ai-reference.md).

### Never get banned: the hard rules
- **Only publish from inside Wallpaper Engine**, with **Workshop → Share Wallpaper on Workshop** in the editor. Never upload with any other tool, script, steamcmd or the Steam website. This tool never uploads, and you shouldn't ask any AI to.
- **Fill in all five publishing values**, with exactly one choice each: **Type, Age Rating, Genre, Resolution and Category**. A missing value or two of one kind (like two genres) can lead to a ban.
- **Choose exactly one genre** and add nothing else to the tags.
- **Set the age rating honestly.** A deliberately wrong rating can get the item removed and the account banned. Real violence and real sexual content aren't allowed at all.
- **Only publish what you have the rights to.** Wallpapers drawn entirely by the tool are yours. If you gave the AI a picture, a song or a font, only publish it if you made it or have permission.

### Best practice: let the editor save it first
This tool writes project files directly, which Wallpaper Engine doesn't officially support. Turning it into a normal editor project before publishing removes that worry:

1. Ask the AI to **copy the wallpaper into Wallpaper Engine** (the `send_to_editor` tool). It shows up in your library and in the editor's **Open** list.
2. **Open it in the editor.** The editor saves its own version about 10 seconds after any change, on **File → Save**, and when you publish. It rewrites the project files in its own format, so afterwards it's an ordinary editor project.
3. **Check that it still looks and works right** in the editor and on your desktop: settings, music, mouse and time of day.
4. **Publish from the editor** and fill in the form.

### Good to know
- **The editor works on its own copy.** Changes you make in the editor don't go back to the tool's copy in the `wallpapers` folder. When the AI updates a copy in the editor's folder, it makes a backup first.
- **Close the project in the editor before the AI changes it.** The editor overwrites the files with its own version, so changes made while the project is open get lost.
- **Make variants with File → Save As**, never by copying a project folder in Explorer. A copied folder keeps the link to the old Workshop item, and publishing it overwrites that item.
- **Keep it light.** A wallpaper runs all day, also on laptops on battery. The AI's checkup (`check_wallpaper`) shows what makes a wallpaper heavy.
- **Read the app's own rules** before your first upload, under **Workshop → Workshop Rules** in Wallpaper Engine.
- **AI-made wallpapers:** there's currently no Workshop rule against them and no required tag. Mentioning "made with AI" in the description is honest and avoids complaints.
- **When in doubt, ask the developers** at info@wallpaperengine.io.

---

## License

[MIT](LICENSE) © 2026 [HUNK2](https://github.com/HUNK2). If you use or share it, please keep the credit.
