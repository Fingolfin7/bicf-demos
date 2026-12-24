# BICF volunteer walkthroughs

Short videos, one per job, with voice and captions. The steps are written below too. Each video takes about a minute.

**Videos 01, 06, 07, 09 and 10 show the old screens.** Events and alerts are now much simpler, so follow the written steps below for those until the videos are recorded again.

Everything was recorded on a private copy of the site with made-up people. For what needs fixing, see [FINDINGS.md](FINDINGS.md).

| I want to… | Video | Who can do it today |
| --- | --- | --- |
| Find my way around | [01](videos/01-find-your-way.mp4) | Editors |
| Create a page | [02](videos/02-create-a-page.mp4) | Editors |
| Upload photos | [03](videos/03-upload-photos.mp4) | Editors |
| Write an article (blog post) | [04](videos/04-write-an-article.mp4) | Editors |
| Send the Friday newsletter | [05](videos/05-friday-newsletter.mp4) | Editors |
| Create a signup sheet | [06](videos/06-signup-sheet.mp4) | Editors |
| Put an event on the calendar | [07](videos/07-event-on-the-calendar.mp4) | Editors |
| See who signed up | [08](videos/08-who-signed-up.mp4) | Event organizers |
| Send a phone notification | [09](videos/09-phone-notification.mp4) | Editors |
| Repeat, move or cancel an event | [10](videos/10-repeat-move-cancel.mp4) | Editors |
| Use the app and sign up | [11](videos/11-using-the-app.mp4) | Everyone |

## Five things to know first

1. **Save draft does not publish.** Click the small arrow beside it, then **Publish**. Don't choose "Submit to Moderators approval", because it locks your page.
2. **Pick dates from the pop-up calendar.** On event pages, articles and newsletters, typing a date like 10.2.2027 can save today's date instead.
3. **Use Events for events.** One form makes the page and the signup. Changing the date or canceling there updates both, and emails everyone who signed up.
4. **An alert sent "Right now" can't be unsent.** A scheduled one can be changed, paused or deleted until it goes out.
5. **Photos must be JPEG, PNG or WebP, and under 5 MB.**

## The steps

### Create a page
1. Pages › Home › plus sign.
2. Add a title, summary and main photo.
3. In the body, click the plus sign, choose **Text**, and write.
4. Small arrow › **Publish**.
5. To put it in the menu: Settings › Menus › plus sign › search for the page › Save.

### Upload photos
1. Images › **Add an image**. You can choose several.
2. Give each one a title that says what it shows, then click **Update**.

### Write an article
1. Articles & newsletters › **New article**.
2. Add a title, author and excerpt, then a **Text** block.
3. Small arrow › **Publish**. It appears under Going deeper and in the app under Read.

### Send the Friday newsletter
1. Articles & newsletters › **New Friday newsletter**.
2. Add a title, author, short introduction and a **Text** block.
3. If you like, add a **Sign-up sheet** block.
4. Small arrow › **Publish**. Nobody has been told yet.
5. Alerts › **New alert**. Write a title and message, choose the newsletter under Link to, tick email if you like, and send.

### Create an event
1. Sign in and click **New event**.
2. Add the name, date, time, place and a sentence about it.
3. If people should sign up, tick **People need to sign up**. Add a line for each thing they can choose, with the number of places.
4. Tick the reminder if everyone with the app should get an alert at 18:00 the day before.
5. **Publish**. It is now on the website and in the app.

For extra questions on the signup, open the event and click **Signup questions and options**.

### See who signed up
1. Click **Events**. Everyone can see how many places are taken. To see names, you need to be an event organizer: then click **See who**.
2. Filter by confirmed or waiting list.
3. Download for Excel if you need a printed list. Delete the file after the event.

### Send or schedule a phone alert
1. Click **Send an alert**.
2. Write a short title and message, and choose the event under Link to. For an event you can leave the message empty.
3. Choose when: right now, at a date and time, or some days before the event. You can repeat it every week, every two weeks or every month.
4. Send or schedule it. **Alerts** lists what is coming up, with Edit, Pause and Delete, and how many phones got the earlier ones.

### Move or cancel an event
* **Move:** Events › the event › change the date › **Save changes**. Everyone signed up is emailed.
* **Cancel:** Events › the event › **Cancel this event**. It stays listed, marked as canceled, and everyone signed up is emailed.

> The site sends real email. When you practise, use your own address and tick **This is only a test event** under More options.

## Recording again

After the site changes, edit the matching script in [recorder/record.py](recorder/record.py), then run:

```
.venv/Scripts/python walkthroughs/recorder/record.py          all videos
.venv/Scripts/python walkthroughs/recorder/record.py 05 07    only these
```

This needs Windows (for the voice), ffmpeg, and Playwright's Chromium. If Playwright can't find its browser, set `BICF_CHROMIUM` to the path of a Chromium program. Set `BICF_FRESH=1` to rebuild the sample data.

The recorder compares every step with a real screenshot. If it prints a line starting with `CHECK`, record that video again.
